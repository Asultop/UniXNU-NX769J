#!/usr/bin/env python3
"""Name the units behind an RBBM or CP interrupt word.

The exec line records three registers that only mean something when their bits
are named: RBBM_INT_0_STATUS says which block raised an interrupt, CP_INTERRUPT_STATUS
says what the command processor objected to, and the mask pair says whether the
bit was even enabled. The bit names come from the pinned a6xx register
description, not from a table copied into this script, so a re-pinned source
cannot silently disagree with the decoder.

Usage: nx769j-gpu-regs.py CAPTURE [-n 5]   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
XML = ROOT / '.cache/adreno-source/drivers/gpu/drm/msm/registers/adreno/a6xx.xml'
EXEC = re.compile(r"NX769J GPU exec: RBBM_STATUS ([0-9a-f]+) INT ([0-9a-f]+) cp-int ([0-9a-f]+)[^\r\n]*")
IFH = re.compile(r"\bifh ([0-9a-f]+)")
MASK = re.compile(r"\bintmask ([0-9a-f]+)")


def bitset(name):
    """{bit: field name} from the register description for one bitset."""
    text = XML.read_text(errors='replace')
    start = text.find('<bitset name="%s"' % name)
    if start < 0:
        raise SystemExit('bitset %s is not in %s' % (name, XML))
    end = text.find('</bitset>', start)
    out = {}
    for field, pos in re.findall(r'<bitfield name="([A-Za-z0-9_]+)" pos="(\d+)"', text[start:end]):
        out.setdefault(int(pos), field)
    return out


def named(value, table):
    return [table[bit] for bit in sorted(table) if value >> bit & 1] or ['none']


def decode_line(text):
    samples = list(EXEC.finditer(text))
    if not samples:
        return ['no NX769J GPU exec line in the capture']
    last = samples[-1]
    first = next((s for s in samples if int(s[3], 16) or int(s[2], 16) & (1 << 23)), None)
    if first and first[0] != last[0]:
        return ['first fault:'] + decode_sample(first) + ['last sample:'] + decode_sample(last)
    return decode_sample(last)


def decode_sample(found):
    text = found[0]
    status, intr, cpint = found.group(1), int(found.group(2), 16), int(found.group(3), 16)
    out = ['RBBM_INT_0_STATUS %08x -> %s' % (intr, ', '.join(named(intr, bitset('A6XX_RBBM_INT_0_MASK')))),
           'CP_INTERRUPT_STATUS %05x -> %s' % (cpint, ', '.join(named(cpint, bitset('A6XX_CP_INT'))))]
    mask = MASK.search(text)
    if mask:
        enabled = int(mask.group(1), 16)
        out.append('mask %08x asserted-and-enabled -> %s'
                   % (enabled, ', '.join(named(intr & enabled, bitset('A6XX_RBBM_INT_0_MASK')))))
    ifh = IFH.search(text)
    if ifh:
        out.append('interface hang control %08x' % int(ifh.group(1), 16))
    if intr >> 23 & 1:
        out.append('verdict: the hang detector fired; the interrupt bits alone do not identify the cause')
    elif cpint:
        out.append('verdict: the command processor objected; check this sample and its ring window')
    elif intr:
        out.append('verdict: no CP error or hang bit in this sample')
    else:
        out.append('verdict: nothing was asserted when the report ran')
    out.append('RBBM_STATUS %s' % status)
    return out


SAMPLE = ('NX769J GPU exec: RBBM_STATUS 00000003 INT 00800001 cp-int 00005 protect 00000824 '
          'opcode 00000067 rptr/wptr 00000120/00000140 shadow 00000000 fence 00000001 smmu-fsr 00000000 '
          'intmask 33d283c2 ifh 00ff0000\n')


def selftest():
    # The recorded mode 11 capture: bit 0 alone is the idle bit, and the CP
    # raised opcode error plus hardware fault.
    real = decode_line('NX769J GPU exec: RBBM_STATUS 00000003 INT 00000001 cp-int 00005 '
                       'protect 00000824 opcode 00000067')
    assert 'RBBM_GPU_IDLE' in real[0], real
    assert 'CP_OPCODE_ERROR' in real[1] and 'CP_HW_FAULT_ERROR' in real[1], real
    assert 'the command processor objected' in ' '.join(real), real
    # A hang capture: bit 23 names the detector, and the mask intersection keeps
    # only the bits that were also enabled.
    hang = decode_line(SAMPLE)
    joined = '\n'.join(hang)
    assert 'RBBM_HANG_DETECT' in joined and 'RBBM_GPU_IDLE' in joined, joined
    # 0x33d283c2 enables bit 23 and not bit 0, so the intersection keeps the
    # hang detector and drops the idle bit: an enabled bit is not an asserted one.
    assert 'asserted-and-enabled -> RBBM_HANG_DETECT' in joined, joined
    assert 'interface hang control 00ff0000' in joined, joined
    assert 'the hang detector fired' in joined, joined
    idle = SAMPLE.replace('00800001 cp-int 00005', '00000001 cp-int 00000')
    fault = SAMPLE.replace('00800001 cp-int 00005', '00900200 cp-int 02001').replace('00ff0000', '40cfffff')
    joined = '\n'.join(decode_line(idle + fault * 2 + idle.split(' intmask')[0]))
    assert joined.count('CP_OPCODE_ERROR_BV') == 1 and 'CP_INTERRUPT_STATUS 00000' in joined, joined
    assert '40cfffff' in joined and '00ff0000' not in joined, joined
    assert 'no NX769J GPU exec line' in decode_line('nothing')[0]
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('capture', nargs='?', type=Path)
    cli.add_argument('-n', type=int, help='optional output limit beyond the first four lines')
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    text = args.capture.read_text(errors='replace') if args.capture else sys.stdin.read()
    for line in decode_line(text)[:None if args.n is None else args.n + 4]:
        print(line)
    return 0


if __name__ == '__main__':
    sys.exit(main())
