#!/usr/bin/env python3
"""Say which porting milestone a stored capture actually supports.

The order the port is being brought up in has five items, and the record claims two of
them are done. A claim is only as good as a capture that grades PASS for it, so this
script finds every stored console log, grades each through the milestone verdicts and
reports the best capture per item. An item with no supporting capture is unsupported,
however the prose reads.

Usage: nx769j-objective-evidence.py   [--out DIR]   |   --selftest
"""
import argparse
import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = ROOT / 'out'
MARKERS = ('kprintf initialized', 'NX769J CDC', 'PMRD: PMTraceWorker', 'panic')
# A console capture can be a hundred megabytes, so grading reads a head and says so.
HEAD_BYTES = 8 << 20
ITEMS = (
    ('1 first light', lambda rows: rows.get('first light') == 'PASS'),
    ('2 cdc frames', lambda rows: rows.get('cdc frames') == 'PASS'),
    ('3 side keys', lambda rows: rows.get('side keys') == 'PASS'),
    ('4 power gauge', lambda rows: rows.get('power gauge') == 'PASS'
        or rows.get('gauge auto') == 'PASS'),
    ('5 gpu stream', lambda rows: rows.get('gpu stream') == 'PASS'
        or rows.get('gpu ring base') == 'PASS'),
)


def milestone():
    path = HERE / 'nx769j-milestone.py'
    spec = importlib.util.spec_from_file_location('milestone', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def is_text(path):
    """A console log is text; a boot image and an object file are not."""
    try:
        head = path.open('rb').read(4096)
    except OSError:
        return False
    return b'\0' not in head


# Only a console log can be evidence. A script that prints a console line, or a fixture
# written to exercise the report, says what someone typed, not what a boot did.
SUFFIXES = ('.log', '.bin', '.txt')
TIMESTAMP = re.compile(r'\[\s*\d+\.\d+\]:')


def captures(root):
    """[(path, text)] for every stored console log under root."""
    found = []
    for path in sorted(root.rglob('*')):
        if not path.is_file() or path.suffix not in SUFFIXES or 'fixture' in path.name:
            continue
        if not is_text(path):
            continue
        try:
            with path.open('r', errors='replace') as handle:
                text = handle.read(HEAD_BYTES)
        except OSError:
            continue
        if any(marker in text for marker in MARKERS) and TIMESTAMP.search(text):
            found.append((path, text))
    return found


def support(rows, item):
    """Where each item stands, given [(path, verdict rows)] for every capture."""
    for path, verdict in rows:
        if item(verdict):
            return (path, verdict)
    return (None, None)


def selftest():
    good = {'first light': 'PASS', 'cdc frames': 'PASS'}
    bad = {'first light': 'FAIL', 'cdc frames': 'FAIL'}
    rows = [(Path('a.log'), bad), (Path('b.log'), good)]
    path, verdict = support(rows, ITEMS[0][1])
    assert path == Path('b.log') and verdict == good, (path, verdict)
    path, _verdict = support(rows, ITEMS[4][1])
    assert path is None, path
    assert ITEMS[3][1]({'gauge auto': 'PASS'}) is True
    assert ITEMS[3][1]({'gauge auto': 'PARTIAL', 'power gauge': 'FAIL'}) is False
    assert is_text(Path(__file__)) is True
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--out', type=Path, default=OUT)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    module = milestone()
    logs = captures(args.out)
    print('captures with a kernel console: %d (graded from the first %d MiB)' % (len(logs), HEAD_BYTES >> 20))
    graded = []
    for path, text in logs:
        graded.append((path, {name: state for name, state, _why in module.verdicts(text)}))
    for label, item in ITEMS:
        path, verdict = support(graded, item)
        if path is None:
            print('%-16s unsupported: no stored capture grades this PASS' % label)
        else:
            print('%-16s %s' % (label, path.relative_to(args.out.parent).as_posix()))
    return 0


if __name__ == '__main__':
    sys.exit(main())
