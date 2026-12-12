#!/usr/bin/env python3
"""Check that every evidence reference in porting.toml resolves.

The record asks each area to state the evidence its level requires. An entry whose
reference no longer exists is a claim with nothing behind it, and a capture path quoted
inside a command or a result is the same claim in passing. Both are checked here so a
milestone cannot be reported as done on the strength of a file that is gone.

Usage: nx769j-evidence-ledger.py   [--record PATH]   |   --selftest
"""
import argparse
import re
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RECORD = ROOT / 'porting.toml'
QUOTED = re.compile(r'(out/[A-Za-z0-9._/\-]+)')
# A capture is kept; a build output is regenerated, so its absence says nothing
# about whether the claim behind it was ever true.
CAPTURE_SUFFIX = ('.bin', '.log', '.txt')


def areas(record):
    return record.get('area') or record.get('areas') or []


def entries(area):
    evidence = area.get('evidence') or []
    return [item for item in evidence if isinstance(item, dict)]


def resolves(reference, root):
    """A reference resolves when it names something that exists under the record root."""
    if not reference:
        return False
    candidate = Path(reference)
    if candidate.is_absolute():
        return candidate.exists()
    return (root / candidate).exists()


def quoted_paths(text, root):
    """Capture paths named in passing, and whether each one is still there."""
    out = []
    for path in sorted(set(QUOTED.findall(text or ''))):
        if not path.endswith(CAPTURE_SUFFIX):
            continue
        out.append((path, (root / path).exists()))
    return out


def ledger(record, root):
    """[(area, entry count, missing references, missing quoted paths)]"""
    rows = []
    for area in areas(record):
        missing, quoted_missing = [], []
        for item in entries(area):
            reference = item.get('reference')
            if reference and not resolves(reference, root):
                missing.append(reference)
            for text in (item.get('command'), item.get('result')):
                for path, present in quoted_paths(text, root):
                    if not present:
                        quoted_missing.append(path)
        rows.append((area.get('id', '?'), len(entries(area)), missing, sorted(set(quoted_missing))))
    return rows


def selftest():
    tmp = Path('selftest-ledger.toml')
    tmp.write_text(
        '[[area]]\n'
        'id = "a"\n'
        'evidence = [\n'
        '  { kind = "source", reference = "porting.toml" },\n'
        '  { kind = "device", reference = "does/not/exist.toml" },\n'
        '  { kind = "device", reference = "porting.toml", result = "see out/gone/file.log here" },\n'
        ']\n', encoding='utf-8')
    try:
        record = tomllib.loads(tmp.read_text(encoding='utf-8'))
    finally:
        tmp.unlink()
    rows = ledger(record, ROOT)
    assert len(rows) == 1, rows
    name, count, missing, quoted = rows[0]
    assert (name, count) == ('a', 3), rows
    assert missing == ['does/not/exist.toml'], missing
    assert quoted == ['out/gone/file.log'], quoted
    # A build output is not a capture and is not held to existing.
    assert quoted_paths('out/x/ios-16.5/nx769j/boot/boot.img', ROOT) == []
    assert quoted_paths('out/a/cdc.bin', ROOT) == [('out/a/cdc.bin', False)]
    assert resolves('porting.toml', ROOT) and not resolves('', ROOT)
    assert not resolves('does/not/exist.toml', ROOT)
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--record', type=Path, default=RECORD)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    record = tomllib.loads(args.record.read_text(encoding='utf-8'))
    rows = ledger(record, args.record.parent)
    total = 0
    for name, count, missing, quoted in rows:
        state = 'ok' if not missing and not quoted else 'incomplete'
        print('%-18s %2d entr%s  %s' % (name, count, 'y' if count == 1 else 'ies', state))
        for reference in missing:
            print('    reference does not resolve: %s' % reference)
        for path in quoted:
            print('    capture named in passing is gone: %s' % path)
        total += len(missing) + len(quoted)
    print('%d area(s), %d unresolved' % (len(rows), total))
    return 0 if total == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
