#!/usr/bin/env python3
"""Report whether a packed kernel carries the components a boot is meant to test.

A capture from an image without the keys component says "no key line" in exactly the same
way as a capture from a phone whose sampler never ran, so the two are indistinguishable
after the fact. Checking the kernel before flashing separates them, and costs one grep.

Usage: nx769j-image-markers.py [KERNEL]   |   --selftest
"""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULT = ROOT / 'out/cdc-shot-host/trace.macho'

MARKERS = (
    ('keys', b'NX769J KEYS baseline', 'the sampler that decides a press'),
    ('gauge', b'NX769J BATT auto', 'the arming that reads the fuel gauge'),
    ('gpu', b'NX769J GPU exec', 'the ring that would start the CP'),
)


def survey(data, markers=MARKERS):
    """[(name, count, note)] for every marker in data."""
    return [(name, data.count(needle), note) for name, needle, note in markers]


def selftest():
    empty = survey(b'\x00' * 64)
    assert [count for _n, count, _m in empty] == [0, 0, 0], empty
    some = survey(b'xx NX769J KEYS baseline pon 00 yy NX769J GPU exec: zz')
    assert some[0][1] == 1 and some[1][1] == 0 and some[2][1] == 1, some
    many = survey(b'NX769J BATT auto\n' * 6)
    assert many[1][1] == 6, many
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('kernel', nargs='?', default=str(DEFAULT))
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    path = Path(args.kernel)
    if not path.exists():
        print('missing: %s' % path)
        return 2
    data = path.read_bytes()
    missing = 0
    for name, count, note in survey(data):
        print('%-6s %-3d %s' % (name, count, note if count else 'ABSENT - a capture cannot show it'))
        missing += 0 if count else 1
    print('%s: %d marker(s) absent' % (path.name, missing))
    return 0 if missing == 0 else 1


if __name__ == '__main__':
    sys.exit(main())