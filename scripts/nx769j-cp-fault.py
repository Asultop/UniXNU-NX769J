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
    0x4a: 'CP_INDIRECT_BUFFER',
}
FIELD = re.compile(r'(RBBM_STATUS|cp-int|opcode|rptr/wptr|shadow|smmu-fsr|wptr) ([0-9a-f/ ]+)')


def fields(line):
    out = {}
    for name, value in FIELD.findall(line):
        out[name] = value.strip()
    return out


def decode(line):
    """(verdict, detail) for one exec line."""
    got = fields(line)
    if 'opcode' not in got or 'rptr/wptr' not in got:
        return 'unreadable', 'the line carries no opcode or no pointer pair'
    opcode = int(got['opcode'], 16)
    rptr, wptr = (int(part, 16) for part in got['rptr/wptr'].split('/'))
    name = OPCODES.get(opcode, 'opcode %02x' % opcode)
    if int(got.get('smmu-fsr', '0'), 16):
        return 'faulted the bus', 'smmu-fsr %s while at %s' % (got['smmu-fsr'], name)
    if rptr == 0 and opcode:
        return 'stopped on the packet', ('the read pointer never left zero and the status register names %s, '
                                           'so the CP began that packet and did not finish it') % name
    if rptr == 0:
        return 'never started', '%d word(s) published and none read' % wptr
    return 'ran', 'the CP read 0x%x of 0x%x published words' % (rptr, wptr)


def selftest():
    line = ('RBBM_STATUS 00000003 cp-int 00005 opcode 00000048 rptr/wptr 00000000/00000040 '
            'shadow 0 smmu-fsr 0')
    verdict, detail = decode(line)
    assert verdict == 'stopped on the packet', verdict
    assert 'CP_ME_INIT' in detail, detail
    ran = 'RBBM_STATUS 00000000 cp-int 00000 opcode 00000000 rptr/wptr 00000040/00000040 shadow 40 smmu-fsr 0'
    assert decode(ran)[0] == 'ran', decode(ran)
    bus = 'RBBM_STATUS 00000003 cp-int 00005 opcode 00000048 rptr/wptr 00000000/00000040 shadow 0 smmu-fsr 00000800'
    assert decode(bus)[0] == 'faulted the bus', decode(bus)
    assert decode('nothing here')[0] == 'unreadable'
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