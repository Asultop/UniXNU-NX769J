#!/usr/bin/env python3
"""Every register constant the port uses has to exist in the pinned map.

A name the map does not define is either a typo that reads as ordinary code or a
constant nothing generates; both end as a write to whatever offset the header
happens to carry. The map's variants attribute is not a substitute for this check:
it records variant ranges ("A7XX-" is A7XX and later), not removals, and registers
the driver skips for a7xx carry no attribute at all.

Usage: nx769j-reg-map-check.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MAPS = [ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/registers/adreno/a6xx.xml',
        ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/registers/adreno/a6xx_gmu.xml']
GPU = ROOT / 'package/gpu'
USED = re.compile(r'\bA740_([A-Z0-9_]+)\b')
# An array (CP_PROTECT and friends) is a register range, so it counts too.
REGISTER = re.compile(r'<(?:reg(?:32|64)|array)\s+offset="(0x[0-9a-fA-F]+)"\s+name="([A-Z0-9_]+)"')


def registers(paths):
    table = {}
    for path in paths:
        for offset, name in REGISTER.findall(path.read_text(errors='replace')):
            table.setdefault(name, int(offset, 16))
    return table


def used(text):
    return sorted({match.group(1) for match in USED.finditer(text)})


def unmapped(table, names):
    return [name for name in names if name not in table]


def selftest():
    text = '<reg32 offset="0x0E18" name="UCHE_FILTER_CNTL"/>\n<reg64 offset="0x0a98" name="CP_BV_RB_RPTR_ADDR" variants="A7XX-"/>\n'
    tmp = ROOT / '.cache/reg-map-selftest.xml'
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(text, encoding='utf-8')
    table = registers([tmp])
    assert table == {'UCHE_FILTER_CNTL': 0x0E18, 'CP_BV_RB_RPTR_ADDR': 0x0a98}, table
    assert unmapped(table, ['UCHE_FILTER_CNTL', 'NOT_A_REGISTER']) == ['NOT_A_REGISTER']
    tmp.unlink()
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    table = registers(MAPS)
    text = '\n'.join(path.read_text(errors='replace') for path in sorted(GPU.glob('*')) if path.is_file())
    names = used(text)
    missing = unmapped(table, names)
    for name in missing:
        print('  %s is not in the pinned map' % name)
    print('port constants: %d, in the pinned map: %d, unmapped: %d'
          % (len(names), len(names) - len(missing), len(missing)))
    return 0 if not missing else 1


if __name__ == '__main__':
    sys.exit(main())
