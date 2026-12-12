#!/usr/bin/env python3
"""Say whether a capture shows the command processor getting past CP_ME_INIT.

The stall this board sits in is specific: the engine is enabled, the ring is attached and the
first packet is the initialisation packet, so the two things that would show movement are a
read pointer that is no longer zero and a stop opcode that is no longer the initialisation
opcode. Both are read from the same capture line, so one reading answers the question.

Usage: nx769j-cp-crossing.py [CAPTURE]   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

EXEC = re.compile(r'NX769J GPU exec:.*?opcode ([0-9a-f]+) rptr/wptr ([0-9a-f]+)/([0-9a-f]+)'
                  r'(?: shadow ([0-9a-f]+))?')
INIT_OPCODE = 0x48


def verdict(text):
    """(state, reason) for the first execution line in a capture."""
    match = EXEC.search(text)
    if not match:
        return 'no evidence', 'the capture carries no execution line'
    opcode = int(match.group(1), 16)
    rptr = int(match.group(2), 16)
    wptr = int(match.group(3), 16)
    shadow = int(match.group(4), 16) if match.group(4) else 0
    if opcode != INIT_OPCODE:
        return 'crossed', 'the stop opcode is %02x, not the initialisation opcode' % opcode
    if rptr or shadow:
        return 'crossed', 'the CP read %d of %d published words' % (rptr, wptr)
    return ('stopped at CP_ME_INIT',
            'the stop opcode is 48 and the read pointer is 0 of %d published words' % wptr)


def selftest():
    stalled = 'NX769J GPU exec: opcode 00000048 rptr/wptr 00000000/00000040 shadow 00000000'
    assert verdict(stalled)[0] == 'stopped at CP_ME_INIT', verdict(stalled)
    moved = 'NX769J GPU exec: opcode 00000048 rptr/wptr 00000008/00000040'
    assert verdict(moved)[0] == 'crossed', verdict(moved)
    shadowed = 'NX769J GPU exec: opcode 00000048 rptr/wptr 00000000/00000040 shadow 00000008'
    assert verdict(shadowed)[0] == 'crossed', verdict(shadowed)
    later = 'NX769J GPU exec: opcode 0000003d rptr/wptr 00000000/00000040'
    assert verdict(later) == ('crossed', 'the stop opcode is 3d, not the initialisation opcode')
    assert verdict('nothing here')[0] == 'no evidence'
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('capture', nargs='?')
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    if not args.capture or args.capture == '-':
        text = sys.stdin.read()
    else:
        text = Path(args.capture).read_text(errors='replace')
    state, reason = verdict(text)
    print('%-22s %s' % (state, reason))
    return 0 if state == 'crossed' else 1


if __name__ == '__main__':
    sys.exit(main())