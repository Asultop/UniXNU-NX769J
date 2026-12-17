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
import tempfile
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
    ('5 gpu stream', lambda rows: rows.get('gpu stream') == 'PASS'),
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
SUFFIXES = ('.cdc', '.log', '.bin', '.txt')
TIMESTAMP = re.compile(r'\[\s*\d+\.\d+\]:')


def captures(root):
    """[(path, text)] for every stored console log under root."""
    found = []
    for path in sorted(root.rglob('*')):
        if path.suffix not in SUFFIXES or 'fixture' in path.name:
            continue
        # is_file() can raise WinError 1920 for an unavailable Windows reparse
        # point. is_text() treats that inaccessible path as non-evidence.
        if not is_text(path):
            continue
        try:
            with path.open('rb') as handle:
                text = handle.read(HEAD_BYTES).decode('utf-8', errors='replace')
        except OSError:
            continue
        if any(marker in text for marker in MARKERS) and TIMESTAMP.search(text):
            found.append((path, text))
    return found


def grades(root, module):
    for path, text in captures(root):
        sidecar = path.with_name('screen.cdcshot')
        frame = module.frame_verdict(path, sidecar) if sidecar.is_file() else None
        yield path, {name: state for name, state, _why in module.verdicts(text, frame=frame)}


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
    assert ITEMS[4][1]({'gpu ring base': 'PASS', 'gpu stream': 'PARTIAL'}) is False
    assert is_text(Path(__file__)) is True
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        console = root / 'boot.cdc'
        console.write_bytes(b'[ 10.000000]: NX769J CDC\nNX769J SHOT1 00000001\n')
        try:
            (root / 'unavailable.log').symlink_to(root / 'missing-target')
        except OSError:
            # Link creation can require Developer Mode on Windows.
            pass
        (root / 'frame-01.png').write_bytes(b'\x89PNG\r\n\x1a\n' + b'\x00' * 8 + b'\0\0\4\x5c\0\0\t\xb0')
        module = milestone()
        graded = list(grades(root, module))
        assert len(graded) == 1 and graded[0][1]['cdc frames'] == 'PARTIAL', graded
        (root / 'screen.cdcshot').write_bytes(b'not a sidecar')
        graded = list(grades(root, module))
        assert graded[0][1]['cdc frames'] == 'FAIL', graded
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--out', type=Path, default=OUT)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    graded = list(grades(args.out, milestone()))
    print('captures with a kernel console: %d (graded from the first %d MiB)' % (len(graded), HEAD_BYTES >> 20))
    for label, item in ITEMS:
        path, verdict = support(graded, item)
        if path is not None:
            print('%-16s %s' % (label, path.relative_to(args.out.parent).as_posix()))
            continue
        print('%-16s unsupported: no stored capture grades this PASS' % label)
    return 0


if __name__ == '__main__':
    sys.exit(main())
