#!/usr/bin/env python3
"""Check that a Metal plugin bundle carries the four names the loader needs.

A bundle that exists but is named wrong fails exactly like a bundle that is absent: the
accelerator asks for a plugin, finds nothing it can load, and the screen stays black. Four
names have to line up - the directory, the executable inside it, the class the kernel asks
for, and the identifier the signature carries - and this reads all four from the bundle.

Usage: nx769j-metal-bundle-check.py BUNDLE_DIR   |   --selftest
"""
import argparse
import plistlib
import sys
import tempfile
from pathlib import Path

PLUGIN = 'NativeAdrenoMetal'
CLASS = 'NativeAdrenoMetalDevice'


def report(bundle):
    """[(name, state, detail)] for the four names."""
    rows = []
    rows.append(('directory', 'ok' if bundle.name == PLUGIN + '.bundle' else 'wrong', bundle.name))
    plist_path = bundle / 'Info.plist'
    if not plist_path.exists():
        rows.append(('plist', 'absent', 'Info.plist'))
        return rows
    try:
        plist = plistlib.loads(plist_path.read_bytes())
    except Exception as exc:
        rows.append(('plist', 'unreadable', str(exc)))
        return rows
    executable = plist.get('CFBundleExecutable')
    rows.append(('executable', 'ok' if executable else 'unset', str(executable)))
    rows.append(('identifier', 'ok' if plist.get('CFBundleIdentifier') else 'unset',
                 str(plist.get('CFBundleIdentifier'))))
    binary = bundle / executable if executable else None
    if not binary or not binary.exists():
        rows.append(('binary', 'absent', str(executable)))
        return rows
    data = binary.read_bytes()
    for name, needle in (('plugin name', PLUGIN), ('class name', CLASS)):
        rows.append((name, 'ok' if needle.encode() in data else 'absent', needle))
    return rows


def selftest():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        good = root / (PLUGIN + '.bundle')
        good.mkdir()
        (good / 'Info.plist').write_bytes(plistlib.dumps(
            {'CFBundleExecutable': PLUGIN, 'CFBundleIdentifier': 'com.apple.' + PLUGIN}))
        (good / PLUGIN).write_bytes(b'\x00' + PLUGIN.encode() + CLASS.encode())
        states = {name: state for name, state, _detail in report(good)}
        assert all(state == 'ok' for state in states.values()), states
        wrong = root / 'Other.bundle'
        wrong.mkdir()
        states = {name: state for name, state, _detail in report(wrong)}
        assert states['directory'] == 'wrong' and states['plist'] == 'absent', states
        (wrong / 'Info.plist').write_bytes(plistlib.dumps({'CFBundleExecutable': 'Other'}))
        states = {name: state for name, state, _detail in report(wrong)}
        assert states['identifier'] == 'unset' and states['binary'] == 'absent', states
        (wrong / 'Other').write_bytes(b'nothing useful')
        states = {name: state for name, state, _detail in report(wrong)}
        assert states['class name'] == 'absent', states
        print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('bundle', nargs='?')
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    if not args.bundle:
        print('nothing to check: pass a bundle directory')
        return 2
    rows = report(Path(args.bundle))
    broken = 0
    for name, state, detail in rows:
        print('%-12s %-8s %s' % (name, state, detail))
        broken += 0 if state == 'ok' else 1
    print('%d name(s) out of line' % broken)
    return 0 if broken == 0 else 1


if __name__ == '__main__':
    sys.exit(main())