#!/usr/bin/env python3
"""Check the chain that leads iOS to a GPU plugin, from the source to the payload.

The kernel publishes MetalPluginName and MetalPluginClassName, and iOS loads the bundle
those name. A payload that carries the kernel and not the bundle cannot reach a GPU driver
however well the command processor behaves, and no console capture says so.

The names are read from the source that sets them: a Mach-O string table stores strings in
whatever order the linker liked, so pairing a key with the bytes that follow it invents a
value. The kernel binary only proves both strings are present.

Usage: nx769j-metal-plugin-audit.py   |   --selftest
"""
import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SOURCE = ROOT / 'package/gpu/GpuPublish.cpp'
KERNEL = ROOT / 'out/cdc-shot-host/trace.macho'
PAYLOAD = ROOT / 'out/power-on/xnu-first/writable-data/installed.fat'
SET = re.compile(r'setProperty\("(MetalPlugin[A-Za-z]*)",\s*"([^"]+)"\)')


def properties(text):
    """{property: value} as the source sets them."""
    return {key: value for key, value in SET.findall(text)}


def bundles(data):
    """Every *.bundle path fragment the payload carries."""
    return sorted({hit.decode('ascii', 'replace') for hit in
                   re.findall(rb'(/?[A-Za-z0-9_./-]+\.bundle)', data)})


def verdict(props, kernel_bytes, present):
    """[(step, state, reason)] for every link in the chain."""
    name = props.get('MetalPluginName')
    klass = props.get('MetalPluginClassName')
    rows = []
    rows.append(('source names a plugin', 'PASS' if name else 'FAIL',
                 name or 'no MetalPluginName assignment'))
    rows.append(('source names a class', 'PASS' if klass else 'FAIL',
                 klass or 'no MetalPluginClassName assignment'))
    if kernel_bytes is not None:
        have = [what for what, value in (('name', name), ('class', klass))
                if value and value.encode() in kernel_bytes]
        rows.append(('kernel carries both strings', 'PASS' if len(have) == 2 else 'FAIL',
                     'both present' if len(have) == 2 else 'present: %s' % (have or 'neither')))
    if not name:
        rows.append(('payload carries the plugin', 'FAIL', 'nothing to look for'))
        return rows
    hit = [path for path in present if name in path]
    rows.append(('payload carries the plugin', 'PASS' if hit else 'FAIL',
                 hit[0] if hit else 'no bundle whose name carries %s' % name))
    return rows


def selftest():
    props = properties('accelerator->setProperty("MetalPluginName", "NativeAdrenoMetal");'
                       'accelerator->setProperty("MetalPluginClassName", "NativeAdrenoMetalDevice");')
    assert props == {'MetalPluginName': 'NativeAdrenoMetal',
                     'MetalPluginClassName': 'NativeAdrenoMetalDevice'}, props
    assert properties('setProperty("Other", "x")') == {}
    paths = bundles(b'/System/Library/Extensions/AGXMetal.bundle/x')
    assert paths == ['/System/Library/Extensions/AGXMetal.bundle'], paths
    rows = verdict(props, b'NativeAdrenoMetal\x00NativeAdrenoMetalDevice', paths)
    assert [state for _s, state, _r in rows] == ['PASS', 'PASS', 'PASS', 'FAIL'], rows
    rows = verdict(props, b'NativeAdrenoMetal', paths)
    assert rows[2][1] == 'FAIL' and 'class' not in rows[2][2].lower(), rows
    assert verdict({'MetalPluginName': 'AGXMetal'}, None, paths)[2][1] == 'PASS'
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    wanted = [path for path in (SOURCE, KERNEL, PAYLOAD) if not path.exists()]
    if wanted:
        print('missing: %s' % ', '.join(str(path) for path in wanted))
        return 2
    props = properties(SOURCE.read_text(encoding='utf-8', errors='replace'))
    rows = verdict(props, KERNEL.read_bytes(), bundles(PAYLOAD.read_bytes()))
    for step, state, reason in rows:
        print('%-32s %-5s %s' % (step, state, reason))
    broken = sum(1 for _s, state, _r in rows if state != 'PASS')
    print('%d broken link(s) in the chain to a GPU plugin' % broken)
    return 0 if broken == 0 else 1


if __name__ == '__main__':
    sys.exit(main())