#!/usr/bin/env python3
"""Report the cache mode of every mapping that a device reads or writes.

A device reads memory directly, so a mapping the CPU wrote through has to be either uncached
or cleaned before the device is told to look at it. A write-combining mapping is neither: the
writes sit in combine buffers until something drains them, and an ordering barrier does not
promise the device can see them. The mode is a property of the buffer's consumer, not a local
style choice, and it is checkable without hardware.

Usage: nx769j-buffer-mapping.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FILES = ('package/gpu/GpuCommand.cpp', 'package/gpu/GpuPower.cpp')
MODE = (
    ('kIOMapInhibitCache', 'uncached'),
    ('kIOMapWriteCombineCache', 'write-combining'),
    ('kIOMapDefaultCache', 'cached'),
)


def mode_of(flags):
    for token, name in MODE:
        if token in flags:
            return name
    return 'default'


def survey(text_by_file):
    """[(file, line, mode)] for each mapping call."""
    rows = []
    for name, text in text_by_file.items():
        for number, line in enumerate(text.splitlines(), 1):
            if 'map(' not in line or 'kIOMap' not in line:
                continue
            rows.append((name, number, mode_of(line)))
    return rows


def verdict(rows):
    combined = [row for row in rows if row[2] == 'write-combining']
    uncached = [row for row in rows if row[2] == 'uncached']
    if not rows:
        return 'no mapping found: the survey is looking at the wrong files'
    if not combined:
        return 'every mapping that carries data is uncached'
    return ('%d mapping(s) are write-combining and %d are uncached: a device that reads a '
            'write-combining buffer sees only what has drained, and a barrier orders '
            'accesses without promising visibility') % (len(combined), len(uncached))


def selftest():
    text = {'a.cpp': 'm->map(kIOMapAnywhere | kIOMapInhibitCache)',
            'b.cpp': 'x = m->map(kIOMapAnywhere | kIOMapWriteCombineCache)'}
    rows = survey(text)
    assert [row[2] for row in rows] == ['uncached', 'write-combining'], rows
    assert 'write-combining and 1 are uncached' in verdict(rows), verdict(rows)
    assert verdict(survey({'c.cpp': 'm->map(kIOMapInhibitCache)'})) == \
        'every mapping that carries data is uncached'
    assert 'wrong files' in verdict([])
    assert mode_of('kIOMapAnywhere') == 'default'
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    texts = {}
    for name in FILES:
        path = ROOT / name
        if path.exists():
            texts[name] = path.read_text(errors='replace')
    rows = survey(texts)
    for name, line, mode in rows:
        print('%-28s %5d  %s' % (name, line, mode))
    print(verdict(rows))
    return 0


if __name__ == '__main__':
    sys.exit(main())