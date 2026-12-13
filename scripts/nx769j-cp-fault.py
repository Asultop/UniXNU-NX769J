#!/usr/bin/env python3
"""Decode a GPU exec line: which packet the CP stopped on, and how far it got.

The line carries five numbers that decide the reading: the read pointer, the write pointer,
the shadow the hardware maintains, the CP interrupt status and the opcode the status
register reports. Read alone, any one of them is ambiguous; together they say whether the
engine never started, started and stopped on a packet, or ran and then wedged.

Usage: nx769j-cp-fault.py [CAPTURE]   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
EXEC = re.compile(r'NX769J GPU exec: (.*)$', re.M)

OPCODES = {
    0x17: 'CP_THREAD_CONTROL',
    0x3d: 'CP_MEM_WRITE',
    0x46: 'CP_EVENT_WRITE',
    0x48: 'CP_ME_INIT',
    0x10: 'CP_NOP',
    0x3f: 'CP_INDIRECT_BUFFER',
    0x65: 'CP_SET_MARKER',
}
FIELD = re.compile(r'(?<![A-Za-z0-9_])(RBBM_STATUS|rptr/wptr|cp-int|opcode|shadow|smmu-fsr|wptr)\s+([0-9a-fA-F]+(?:/[0-9a-fA-F]+)?)(?=\s|$)')


def fields(line):
    out = {}
    for name, value in FIELD.findall(line):
        out[name] = value.strip()
    return out


def decode(line):
    """(verdict, detail) for one exec line."""
    got = fields(line)
    if 'opcode' not in got or '/' in got['opcode'] or '/' not in got.get('rptr/wptr', ''):
        return 'unreadable', 'the line carries no opcode or no pointer pair'
    opcode = int(got['opcode'], 16)
    # CP_SQE_STAT_DATA may report the complete PM4 type-7 header (for example
    # 70e50001). The builder-derived PM4 header layout places its opcode in bits 22:16.
    decoded_opcode = (opcode >> 16) & 0x7f if opcode & 0xf0000000 == 0x70000000 else opcode
    rptr, wptr = (int(part, 16) for part in got['rptr/wptr'].split('/'))
    name = OPCODES.get(decoded_opcode, 'opcode %02x' % decoded_opcode)
    if '/' in got.get('smmu-fsr', ''):
        return 'unreadable', 'invalid SMMU status'
    fsr = int(got.get('smmu-fsr', '0'), 16)
    faults = fsr & ~0x600  # FSR[10:9] describe the context format; 0x400 is AArch64.
    if faults:
        return 'faulted the bus', 'smmu-fsr fault bits 0x%x (raw 0x%x) while at %s' % (faults, fsr, name)
    if rptr == 0 and opcode:
        return 'stopped on the packet', ('the read pointer never left zero and the status register names %s, '
                                           'so the CP began that packet and did not finish it') % name
    if rptr == 0:
        return 'never started', '%d word(s) published and none read' % wptr
    return 'ran', 'the CP read 0x%x of 0x%x published words; last opcode %s' % (rptr, wptr, name)


def selftest():
    base = 'RBBM_STATUS 00000001 INT 00100000 cp-int 00000 protect 00000000 stat 1 opcode 70e50001 '
    tail = 'shadow 9b fence 5 rptraddr 300000 sqe 100000 {fsr} intmask 33d283c2 ifh 40cfffff wptr 5/0/0/0 fencepolls 5'
    good = base + 'rptr/wptr 9b/9b ' + tail.format(fsr='smmu-fsr 400')
    assert fields(good)['smmu-fsr'] == '400', fields(good)
    verdict, detail = decode(good)
    assert verdict == 'ran' and '0x9b of 0x9b' in detail, (verdict, detail)
    assert 'CP_SET_MARKER' in detail

    thread = ('RBBM_STATUS 00000003 INT 00000001 cp-int 00005 protect 00000824 stat 1 '
              'opcode 00000017 rptr/wptr 00000000/00000040 shadow 0 fence 0 smmu-fsr 0')
    verdict, detail = decode(thread)
    assert verdict == 'stopped on the packet' and 'CP_THREAD_CONTROL' in detail, (verdict, detail)
    indirect = ('RBBM_STATUS 00000001 INT 00000000 cp-int 00000 protect 00000000 stat 1 '
                'opcode 0000003f rptr/wptr 00000040/00000040 shadow 40 fence 1 smmu-fsr 0')
    assert 'CP_INDIRECT_BUFFER' in decode(indirect)[1], decode(indirect)

    ran = ('RBBM_STATUS 00000000 cp-int 00000 opcode 00000000 rptr/wptr 00000040/00000040 '
           'shadow 40 smmu-fsr 0')
    assert decode(ran)[0] == 'ran', decode(ran)
    for raw, fault in [('402', '2'), ('800', '800'), ('80000601', '80000001')]:
        bus = 'RBBM_STATUS 00000003 cp-int 00005 opcode 00000048 rptr/wptr 00000000/00000040 shadow 0 smmu-fsr ' + raw
        verdict, detail = decode(bus)
        assert verdict == 'faulted the bus' and 'fault bits 0x' + fault in detail, (raw, verdict, detail)
    assert decode('opcode 123 rptr/wptr 80')[0] == 'unreadable'
    assert decode('NX769J GPU exec: nothing here')[0] == 'unreadable'
    assert 'cp-int' not in fields(good).get('RBBM_STATUS', '')
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('capture', nargs='?')
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    paths = [Path(args.capture)] if args.capture else sorted(ROOT.glob('out/cdc-shot-host/*.log'))
    seen = 0
    for path in paths:
        if not path.exists():
            continue
        for match in EXEC.finditer(path.read_text(errors='replace')):
            seen += 1
            verdict, detail = decode(match.group(1))
            print('%s: %s' % (path.name, verdict))
            print('  %s' % detail)
    print('%d exec line(s) read' % seen)
    return 0


if __name__ == '__main__':
    sys.exit(main())