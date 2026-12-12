#!/usr/bin/env python3
"""Enumerate the files a NativeAdrenoMetal bundle needs and say which exist here.

The payload carries no bundle whose name matches the plugin the kernel publishes, so Metal
discovery has nothing to load. A count of the gap is more useful than that sentence: the
sibling port's patches name every file the bundle is built from, and this reports, per file,
whether this repository has it.

Usage: nx769j-metal-bundle-plan.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'
# One root, not a search: our own package/gpu/README.md has the same name as the
# sibling's and matched it, which would have counted a file that says nothing about
# the bundle as progress.
CANDIDATES = ('package/gpu/metal',)
ADDED = re.compile(r'^\+\+\+ b/(\S+)', re.M)
GROUPS = (
    ('entry', ('NativeAdrenoMetalPlugin',)),
    ('frontend', ('NativeBridgeMetalFrontend', 'NativeTurnipSmoke', 'PrimeShaders')),
    ('bridge', ('bridge/',)),
    ('support', ('shaders/', 'RenderWorkerScheduling', 'README')),
)


def wanted(patch_dir):
    """Sorted files the bundle is built from, as the sibling's patches add them."""
    names = set()
    for patch in sorted(Path(patch_dir).glob('*adrenometal*.patch')):
        names.update(ADDED.findall(patch.read_text(encoding='utf-8', errors='replace')))
    return sorted(name for name in names if not name.endswith('/dev/null'))


def group_of(name):
    for label, needles in GROUPS:
        if any(needle in name for needle in needles):
            return label
    return 'other'


def locate(name, root, candidates=CANDIDATES):
    """First existing counterpart of name under the candidates, or None."""
    for base in candidates:
        path = Path(root) / base / name
        if path.exists():
            return path
    return None


def report(names, root, candidates=CANDIDATES):
    """[(name, group, found path or None)] for every required file."""
    return [(name, group_of(name), locate(name, root, candidates)) for name in names]


def selftest(tmp):
    base = Path(tmp)
    patch = base / 'a-adrenometal-x.patch'
    patch.parent.mkdir(parents=True, exist_ok=True)
    patch.write_text('+++ b/One.mm\n+++ b/bridge/Two.rs\n+++ /dev/null\n'
                     '+++ b/One.mm\n+++ b/shaders/three.ll\n', encoding='utf-8')
    names = wanted(base)
    assert names == ['One.mm', 'bridge/Two.rs', 'shaders/three.ll'], names
    assert group_of('One.mm') == 'other' and group_of('bridge/Two.rs') == 'bridge', 'groups'
    assert group_of('shaders/three.ll') == 'support'
    tree = base / 'tree'
    (tree / 'package/gpu/metal').mkdir(parents=True)
    (tree / 'package/gpu/metal/One.mm').write_text('x')
    rows = report(names, tree)
    assert [bool(found) for _n, _g, found in rows] == [True, False, False], rows
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            selftest(tmp)
        return 0
    names = wanted(PATCHES)
    if not names:
        print('no patches under %s' % PATCHES)
        return 2
    rows = report(names, ROOT)
    have = sum(1 for _n, _g, found in rows if found)
    for name, group, found in rows:
        print('%-34s %-8s %s' % (name, group, found.relative_to(ROOT) if found else 'absent'))
    print('%d of %d file(s) present' % (have, len(rows)))
    plists = sorted(ROOT.glob('package/gpu/metal/**/Info.plist'))
    print('Info.plist: %s' % (plists[0].relative_to(ROOT) if plists else 'absent, and a bundle needs one'))
    return 0 if have == len(rows) else 1


if __name__ == '__main__':
    sys.exit(main())