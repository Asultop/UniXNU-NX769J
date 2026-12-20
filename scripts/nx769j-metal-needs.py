"""List what an imported Metal source needs from crates this repository does not have.

A source that fails to compile on a missing crate is not a file with a typo, it is a file with a
dependency, and the useful number is which paths are missing and how many symbols the file uses
from each. That is what this prints.
"""
import argparse
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCES = ROOT / 'package/gpu/metal'

USE = re.compile(r'^use\s+([A-Za-z0-9_]+)(?:::([A-Za-z0-9_:{}, ]+))?;', re.M)


def imports(text):
    """(crate, tail, names) for every use statement."""
    found = []
    for crate, tail in USE.findall(text):
        tail = (tail or '').strip()
        names = [part.strip().split('::')[-1] for part in tail.replace('{', ',').replace('}', '').split(',')
                 if part.strip() and not part.strip().endswith('::')]
        found.append((crate, tail, names))
    return found


def resolve(crate, root):
    """Where this crate could come from: a local module, or nothing."""
    if crate == 'std':
        return 'stdlib'
    for base in ('package/gpu/metal', 'package/gpu'):
        if (Path(root) / base / (crate + '.rs')).exists() or (Path(root) / base / crate).is_dir():
            return base
    return 'absent'


def usage(text, names):
    """How many times each imported name appears outside its use statement."""
    body = chr(10).join(line for line in text.splitlines() if not line.startswith('use '))
    counts = Counter()
    for name in names:
        bare = name.split(' as ')[0].strip()
        if bare:
            counts[bare] = len(re.findall(r'\b' + re.escape(bare) + r'\b', body))
    return counts


def report(path, root):
    text = Path(path).read_text(encoding='utf-8', errors='replace')
    rows = []
    for crate, tail, names in imports(text):
        counts = usage(text, names or [crate])
        rows.append((crate, tail, resolve(crate, root), sum(counts.values())))
    return rows


def selftest():
    sample = chr(10).join([
        'use crate::library::Library;',
        'use sample_backend::metal::{PixelFormat, TextureType};',
        'use std::sync::Arc;',
        '',
        'fn make() -> Library { Library::new() }',
        'fn fmt() -> (PixelFormat, TextureType) { (PixelFormat::A, TextureType::B) }',
    ])
    found = imports(sample)
    assert found[0][0] == 'crate', found
    assert found[1][2] == ['PixelFormat', 'TextureType'], found[1]
    counts = usage(sample, ['Library'])
    assert counts['Library'] == 2, counts
    assert resolve('std', '.') == 'stdlib'
    assert resolve('sample_backend', '.') == 'absent'
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--source')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    paths = [Path(args.source).resolve()] if args.source else sorted(SOURCES.rglob('*.rs'))
    total_missing = 0
    for path in paths:
        rows = report(path, ROOT)
        print(path.relative_to(ROOT))
        for crate, tail, where, uses in rows:
            print('  %-22s %-46s %-8s %d use(s)' % (crate, tail[:46], where, uses))
            total_missing += 1 if where == 'absent' else 0
    print('%d import(s) that resolve nowhere' % total_missing)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
