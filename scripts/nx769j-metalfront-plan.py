#!/usr/bin/env python3
"""Inventory the sibling port's Metal frontend patches against this board's ABI record.

The nx789j port reached SpringBoard compositing through a Metal-to-Vulkan bridge:
an ObjC++ IOKit frontend (NativeBridgeMetalFrontend.mm, NativeAdrenoMetalPlugin.mm)
over a Rust bridge built on metal2vulkan. Its gpu2 patch series is the record of what
had to change after the first boots, so it is the shortest honest description of the
work this board's frontend still owes.

This script does not apply anything. It counts what each patch touches, ranks the
files by how many patches needed them, and checks the IOKit identifiers the patches
name against the ABI this board measured from the 20F66 kernelcache, so a step that
would bind to something 16.5 does not have is named before it is attempted rather
than after a boot.

Usage: nx769j-metalfront-plan.py   [--patches DIR]   |   --selftest
"""
import argparse
import collections
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PATCHES = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2'
ABI = HERE / 'data/nx769j-iogpu-abi.json'
TOUCHED = re.compile(r'^\+\+\+ b/(.+)$', re.M)
HUNK = re.compile(r'^@@ [^@]*@@ ?(.*)$', re.M)
IOKIT_NAME = re.compile(r'\b((?:IOGPU|IOAccel|AGX|IOHID|IOSurface)[A-Za-z0-9_]*)')

LAYERS = (
    ('.rs', 'rust bridge'),
    ('.mm', 'objc++ frontend'),
    ('.h', 'header'),
    ('.ll', 'shader'),
    ('.md', 'docs'),
)


def layer_of(path):
    for suffix, name in LAYERS:
        if path.endswith(suffix):
            return name
    return 'other'


def inventory(paths):
    """[{name, lines, files, layer counts, hunk contexts, iokit names}] per patch."""
    rows = []
    for path in sorted(paths):
        text = path.read_text(errors='replace')
        files = TOUCHED.findall(text)
        layers = collections.Counter(layer_of(name) for name in files)
        rows.append({
            'name': path.name,
            'lines': len(text.splitlines()),
            'files': files,
            'layers': layers,
            'contexts': [hunk.strip() for hunk in HUNK.findall(text)][:3],
            'iokit': sorted(set(IOKIT_NAME.findall(text))),
        })
    return rows


def hot_spots(rows):
    """[(file, patches that touched it)] most-touched first."""
    counts = collections.Counter()
    for row in rows:
        counts.update(set(row['files']))
    return counts.most_common()


def abi_names(record):
    """Every class and selector name the ABI record mentions."""
    text = json.dumps(record)
    return set(re.findall(r'[A-Za-z_][A-Za-z0-9_]{3,}', text))


def category(name):
    """Which side of the kernel boundary a name lives on.

    Only the kernel side is testable against the ABI record measured from the
    kernelcache: IOSurface is CoreSurface in userland and IOGPUMetal* is Apple's
    userland Metal driver, so neither belongs in that comparison."""
    if name.startswith('IOSurface'):
        return 'userland surface'
    if name.startswith('IOGPUMetal'):
        return 'userland metal driver'
    if name.startswith('AGX'):
        return 'accelerator'
    return 'kernel abi'


def classify(rows, known):
    """[(patch, [(iokit name, 'known'|'unknown')])] for names this board must provide."""
    out = []
    for row in rows:
        if not row['iokit']:
            continue
        out.append((row['name'], [(name, category(name), 'known' if name in known else 'unknown')
                                  for name in row['iokit']]))
    return out


def selftest():
    tmp = Path('selftest-patch.patch')
    tmp.write_text(
        '--- a/NativeBridgeMetalFrontend.mm\n'
        '+++ b/NativeBridgeMetalFrontend.mm\n'
        '@@ -1,2 +1,2 @@ NativeAdrenoMetalPlugin\n'
        '-old\n+new\n'
        '+++ b/bridge/NativeMetalBridge.rs\n'
        '@@ -9,1 +9,1 @@\n'
        '-a\n+b\n', encoding='utf-8')
    try:
        rows = inventory([tmp])
    finally:
        tmp.unlink()
    assert rows[0]['lines'] == 9, rows[0]['lines']
    assert rows[0]['files'] == ['NativeBridgeMetalFrontend.mm', 'bridge/NativeMetalBridge.rs'], rows
    assert rows[0]['layers']['objc++ frontend'] == 1 and rows[0]['layers']['rust bridge'] == 1, rows
    assert rows[0]['contexts'][0] == 'NativeAdrenoMetalPlugin', rows[0]['contexts']
    assert hot_spots(rows)[0][1] == 1
    got = classify([{'name': 'p', 'iokit': ['IOGPUDevice', 'IOAccelNothing']}],
                   abi_names({'provider': 'IOGPU', 'methods': ['IOGPUDevice']}))
    assert ('IOGPUDevice', 'kernel abi', 'known') in got[0][1], got
    assert ('IOAccelNothing', 'kernel abi', 'unknown') in got[0][1], got
    assert category('IOSurfaceGetSeed') == 'userland surface'
    assert category('IOGPUMetalCommandBuffer') == 'userland metal driver'
    assert category('AGXAccelerator') == 'accelerator'
    assert abi_names({}) == set()
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--patches', default=str(PATCHES))
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    directory = Path(args.patches)
    paths = sorted(p for p in directory.glob('*adrenometal*.patch'))
    if not paths:
        print('no adrenometal patches under %s' % directory)
        return 1
    rows = inventory(paths)
    print('patches: %d' % len(rows))
    layers = collections.Counter()
    for row in rows:
        layers.update(row['layers'])
    for name, count in layers.most_common():
        print('  %-18s %3d touched file(s)' % (name, count))
    print('\nhot spots - files more than one patch had to change again:')
    for name, count in hot_spots(rows):
        if count > 1:
            print('  %2d  %s' % (count, name))
    record = json.loads(ABI.read_text()) if ABI.exists() else {}
    known = abi_names(record)
    print('\nIOKit identifiers the patches name, against the 16.5 ABI record:')
    unknown = 0
    by_category = collections.Counter()
    for _patch, names in classify(rows, known):
        for name, kind, _state in names:
            by_category[kind] += 1
    for kind, count in by_category.most_common():
        print('  %-22s %3d reference(s)' % (kind, count))
    for patch, names in classify(rows, known):
        missing = [name for name, kind, state in names if kind == 'kernel abi' and state == 'unknown']
        unknown += len(missing)
        if missing:
            print('  %-40s missing from the ABI record: %s' % (patch, ' '.join(missing)))
    print('  %d kernel-ABI name(s) not in the record' % unknown)
    print('\nfirst hunk context per patch:')
    for row in rows:
        if row['contexts']:
            print('  %-40s %s' % (row['name'], row['contexts'][0][:60]))
    return 0


if __name__ == '__main__':
    sys.exit(main())
