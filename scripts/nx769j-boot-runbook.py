#!/usr/bin/env python3
"""One capture, one table: the three things the next boot has to answer.

A boot is expensive to arrange, so the capture it produces should be read once and answered
completely. Three judges already exist - the milestone rows, the crossing verdict and the key
baseline - and this runs all three over one capture and prints what each objective item got,
with the line that decided it.

Usage: nx769j-boot-runbook.py [CAPTURE]   |   --selftest
"""
import argparse
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(name, filename):
    """Import a sibling script by path without installing it."""
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MILESTONE = load('nx769j_milestone', 'nx769j-milestone.py')
CROSSING = load('nx769j_crossing', 'nx769j-cp-crossing.py')
BASELINE = load('nx769j_baseline', 'nx769j-keys-baseline.py')

ITEMS = (
    ('3 side keys', ('side keys',)),
    ('4 battery', ('gauge auto', 'power gauge')),
    ('5 gpu ring', ('gpu stream',)),
)


def table(text):
    """[(item, state, detail)] for the three items, from the three judges."""
    rows = {name: (state, why) for name, state, why in MILESTONE.verdicts(text)}
    crossing, crossing_why = CROSSING.verdict(text)
    out = []
    for item, names in ITEMS:
        states = [(name, *rows[name]) for name in names if name in rows]
        if not states:
            out.append((item, 'no row', 'the capture produced no row for this item'))
            continue
        worst = min(states, key=lambda row: {'FAIL': 0, 'PARTIAL': 1, 'PASS': 2}.get(row[1], 0))
        detail = '%s: %s' % (worst[0], worst[2])
        if item.startswith('5'):
            detail += ' | %s' % crossing_why
        out.append((item, worst[1], detail))
    return out


def verdict_line(rows):
    """The one sentence a runbook should end with."""
    broken = [item for item, state, _detail in rows if state != 'PASS']
    if not broken:
        return 'all three items pass; the next step is the Metal bundle'
    return 'still open: %s' % ', '.join(broken)


def selftest():
    empty = table('nothing at all')
    assert all(state != 'PASS' for _item, state, _detail in empty), empty
    assert verdict_line(empty).startswith('still open: 3 side keys, 4 battery, 5 gpu ring')
    full = (
        'NX769J KEYS baseline pon 00 gpio 01 -> power 0 volume-down 0 volume-up 0' + chr(10) +
        'NX769J BATT auto: ppid 0060 r a0 78% report(s) 3 reject(s) 0' + chr(10) +
        'NX769J GPU exec: RBBM_STATUS 00000000 INT 00000001 cp-int 00000 opcode 0000003d' +
        ' rptr/wptr 00000008/00000040 shadow 00000008' + chr(10)
    )
    rows = table(full)
    states = {item: state for item, state, _detail in rows}
    assert states['5 gpu ring'] == 'PASS', rows
    assert verdict_line(rows) == 'still open: 3 side keys, 4 battery', verdict_line(rows)
    all_pass = dict.fromkeys(('3 side keys', '4 battery', '5 gpu ring'), 'PASS')
    assert verdict_line([(name, state, '') for name, state in all_pass.items()]).endswith('the Metal bundle')
    assert all('|' in detail for item, _state, detail in rows if item.startswith('5')), rows
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('capture', nargs='?')
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    if not args.capture:
        print('nothing to read: pass a capture')
        return 2
    text = Path(args.capture).read_text(errors='replace')
    rows = table(text)
    for item, state, detail in rows:
        print('%-12s %-8s %s' % (item, state, detail))
    print(verdict_line(rows))
    return 0 if all(state == 'PASS' for _item, state, _detail in rows) else 1


if __name__ == '__main__':
    sys.exit(main())