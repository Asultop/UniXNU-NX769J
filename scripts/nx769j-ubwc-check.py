#!/usr/bin/env python3
"""Recompute the UBWC register values and compare them with the port.

The six writes come from a6xx_set_ubwc_config() in the pinned source, and every
field comes from the a740 branch of a6xx_calc_ubwc_config(). Checking the port
against the numbers it should produce catches a transposed field, which reads as
ordinary code and only shows up as a tiled-texture fault on hardware.

Usage: nx769j-ubwc-check.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PORT = ROOT / 'package/gpu/GpuCommand.cpp'

# a6xx_calc_ubwc_config(), a740-family branch (highest_bank_bit 16, amsbc 1,
# rgb565_predicator 1, uavflagprd_inv 2, macrotile_mode 1) plus the defaults it
# leaves alone (min_acc_len 0, ubwc_swizzle 0x6).
HBB = 16 - 13
HBB_HI, HBB_LO = HBB >> 2, HBB & 3
SWIZZLE = 0x6
CONFIG = {
    'hbb_hi': HBB_HI,
    'hbb_lo': HBB_LO,
    'ubwc_mode': SWIZZLE & 1,
    'level2_dis': 0 if SWIZZLE & 2 else 1,
    'rgb565': 1,
    'amsbc': 1,
    'min_acc': 0,
    'uavflagprd_inv': 2,
    'macrotile': 1,
}


def expected():
    c = CONFIG
    return {
        'RB_NC_MODE_CNTL': (c['level2_dis'] << 12 | c['rgb565'] << 11 | c['hbb_hi'] << 10
                            | c['amsbc'] << 4 | c['min_acc'] << 3 | c['hbb_lo'] << 1 | c['ubwc_mode']),
        'TPL1_NC_MODE_CNTL': (c['level2_dis'] << 6 | c['hbb_hi'] << 4 | c['min_acc'] << 3
                              | c['hbb_lo'] << 1 | c['ubwc_mode']),
        'SP_NC_MODE_CNTL': (c['level2_dis'] << 12 | c['hbb_hi'] << 10 | c['uavflagprd_inv'] << 4
                            | c['min_acc'] << 3 | c['hbb_lo'] << 1 | c['ubwc_mode']),
        'GRAS_NC_MODE_CNTL': c['hbb_lo'] << 5,
        'UCHE_MODE_CNTL': c['min_acc'] << 23 | c['hbb_lo'] << 21,
        'RBBM_NC_MODE_CNTL': c['macrotile'],
    }


WRITE = re.compile(r'gpuWrite\(A740_(\w+),\s*([^;]+)\);')
SAFE = re.compile(r'^[\d\s|<>()ux]+$')


def port_values(text):
    found = {}
    for name, expr in WRITE.findall(text):
        if not SAFE.match(expr):
            continue
        python = re.sub(r'(\d)u\b', r'\1', expr.strip())
        try:
            found[name] = eval(python, {'__builtins__': {}}, {})
        except SyntaxError:
            continue
    return found


def compare(want, got):
    rows = []
    for name in sorted(want):
        if name not in got:
            rows.append((name, hex(want[name]), None, 'not written'))
        elif got[name] == want[name]:
            rows.append((name, hex(want[name]), hex(got[name]), 'match'))
        else:
            rows.append((name, hex(want[name]), hex(got[name]), 'MISMATCH'))
    return rows


def selftest():
    want = expected()
    assert want['RB_NC_MODE_CNTL'] == 0x816, hex(want['RB_NC_MODE_CNTL'])
    assert want['SP_NC_MODE_CNTL'] == 0x26, hex(want['SP_NC_MODE_CNTL'])
    assert want['GRAS_NC_MODE_CNTL'] == 0x60, hex(want['GRAS_NC_MODE_CNTL'])
    assert want['UCHE_MODE_CNTL'] == 0x600000, hex(want['UCHE_MODE_CNTL'])
    text = 'gpuWrite(A740_RB_NC_MODE_CNTL, (1u << 11) | (1u << 4) | (3u << 1));'
    assert port_values(text) == {'RB_NC_MODE_CNTL': 0x816}, port_values(text)
    rows = compare({'RB_NC_MODE_CNTL': 0x816}, {'RB_NC_MODE_CNTL': 0x800})
    assert rows[0][3] == 'MISMATCH', rows
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    want = expected()
    got = port_values(PORT.read_text(errors='replace'))
    rows = compare(want, got)
    for name, want_v, got_v, verdict in rows:
        print('  %-20s want %-9s port %-9s %s' % (name, want_v, got_v or '-', verdict))
    bad = [row for row in rows if row[3] != 'match']
    print('ubwc registers: %d checked, %d missing or wrong' % (len(rows), len(bad)))
    return 0 if not bad else 1


if __name__ == '__main__':
    sys.exit(main())
