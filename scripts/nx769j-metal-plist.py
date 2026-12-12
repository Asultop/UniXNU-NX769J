"""Check that the Metal bundle plist matches what the kernel publishes.

A bundle whose name disagrees with MetalPluginName is never loaded, and that failure is silent:
discovery simply finds nothing. So the plist is compared against the property strings in
GpuPublish.cpp rather than against a copy, and the entry source is reported separately because a
plist naming a binary that does not exist is the same silence one step later.
"""
import argparse
import plistlib
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PLIST = ROOT / 'package/gpu/metal/Info.plist'
SOURCE = ROOT / 'package/gpu/GpuPublish.cpp'
ENTRY = ROOT / 'package/gpu/metal'

PROPERTY = re.compile(r'setProperty\("([A-Za-z]+)",\s*"([^"]+)"\)')


def published(source):
    """The property strings the kernel sets on the accelerator."""
    found = {}
    for key, value in PROPERTY.findall(Path(source).read_text(encoding='utf-8', errors='replace')):
        found.setdefault(key, []).append(value)
    return found


def judge(plist_path, source_path, entry_dir):
    """Return a list of (check, ok, detail)."""
    checks = []
    try:
        table = plistlib.loads(Path(plist_path).read_bytes())
    except FileNotFoundError:
        return [('plist present', False, 'missing %s' % plist_path)]
    except Exception as exc:
        return [('plist parses', False, '%s: %s' % (type(exc).__name__, exc))]
    checks.append(('plist parses', True, '%d key(s)' % len(table)))
    props = published(source_path)
    want_name = props.get('MetalPluginName', [None])[0]
    want_class = props.get('MetalPluginClassName', [None])[0]
    checks.append(('CFBundleName matches MetalPluginName',
                   table.get('CFBundleName') == want_name,
                   '%r vs %r' % (table.get('CFBundleName'), want_name)))
    checks.append(('MetalPluginClassName matches the kernel',
                   table.get('MetalPluginClassName') == want_class,
                   '%r vs %r' % (table.get('MetalPluginClassName'), want_class)))
    checks.append(('package type is a bundle',
                   table.get('CFBundlePackageType') == 'BNDL',
                   repr(table.get('CFBundlePackageType'))))
    executable = table.get('CFBundleExecutable') or ''
    checks.append(('identifier names the bundle',
                   (table.get('CFBundleIdentifier') or '').endswith(want_name or ''),
                   repr(table.get('CFBundleIdentifier'))))
    source = Path(entry_dir) / (executable + '.mm')
    checks.append(('entry source exists', source.exists(),
                   '%s %s' % (source.name, 'present' if source.exists() else 'absent')))
    return checks


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as room:
        room = Path(room)
        source = room / 'GpuPublish.cpp'
        source.write_text('accelerator->setProperty("MetalPluginName", "NativeAdrenoMetal");' + chr(10)
                          + 'accelerator->setProperty("MetalPluginClassName", "NativeAdrenoMetalDevice");' + chr(10),
                          encoding='utf-8')
        good = {'CFBundleName': 'NativeAdrenoMetal', 'CFBundleExecutable': 'NativeAdrenoMetalPlugin',
                'CFBundleIdentifier': 'com.unixnu.NativeAdrenoMetal', 'CFBundlePackageType': 'BNDL',
                'MetalPluginClassName': 'NativeAdrenoMetalDevice'}
        (room / 'Info.plist').write_bytes(plistlib.dumps(good))
        (room / 'NativeAdrenoMetalPlugin.mm').write_text('// entry' + chr(10), encoding='utf-8')
        results = judge(room / 'Info.plist', source, room)
        assert all(ok for _, ok, _ in results), [row for row in results if not row[1]]

        wrong = dict(good)
        wrong['CFBundleName'] = 'AGXAccelerator'
        (room / 'Info.plist').write_bytes(plistlib.dumps(wrong))
        results = judge(room / 'Info.plist', source, room)
        failed = [name for name, ok, _ in results if not ok]
        assert failed == ['CFBundleName matches MetalPluginName'], failed

        (room / 'Info.plist').unlink()
        results = judge(room / 'Info.plist', source, room)
        assert results[0][0] == 'plist present' and not results[0][1], results

        (room / 'Info.plist').write_bytes(plistlib.dumps(good))
        (room / 'NativeAdrenoMetalPlugin.mm').unlink()
        results = judge(room / 'Info.plist', source, room)
        failed = [name for name, ok, _ in results if not ok]
        assert failed == ['entry source exists'], failed
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    results = judge(PLIST, SOURCE, ENTRY)
    failed = 0
    for name, ok, detail in results:
        print('%-40s %-6s %s' % (name, 'ok' if ok else 'failed', detail))
        failed += 0 if ok else 1
    print('%d check(s), %d failed' % (len(results), failed))
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
