"""Check the installed bundle layout against the name the kernel publishes.

Metal discovery looks for a bundle whose directory name equals MetalPluginName. A plist that agrees
with the kernel is not enough if the directory it sits in is named something else, and that failure is
silent: nothing is found and nothing is logged.
"""
import argparse
import plistlib
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PLIST = ROOT / 'package/gpu/metal/Info.plist'
SOURCE = ROOT / 'package/gpu/GpuPublish.cpp'
OUT = ROOT / 'out/gpu-bundle'

PROPERTY = re.compile(r'setProperty\("MetalPluginName",\s*"([^"]+)"\)')
# The names the plugin resolves at runtime, checked against its source in the same judge.
DRIVER = 'libvulkan_freedreno.dylib'
CLIENTS = 'NativeAdrenoMetal.clients'
PLUGIN_SOURCE = ROOT / '3rds/nx789j-hakios-ios26/patches/gpu2/t125-RedwoodMetalPlugin.mm'


def plugin_name(source):
    match = PROPERTY.search(Path(source).read_text(encoding='utf-8', errors='replace'))
    return match.group(1) if match else None


def judge(root, plist_path, name):
    """Return (rows, bundle_dir) for the layout under root."""
    rows = []
    rows.append(('the kernel names a plugin', bool(name), name or 'missing'))
    source = PLUGIN_SOURCE.read_text(encoding='utf-8', errors='replace') if PLUGIN_SOURCE.is_file() else ''
    rows.append(('the source asks for the driver by this name', DRIVER in source, DRIVER))
    if not name:
        return rows, None
    bundle = Path(root) / (name + '.bundle')
    rows.append(('bundle directory exists', bundle.is_dir(), str(bundle)))
    plist = bundle / 'Info.plist'
    if not plist.exists():
        rows.append(('bundle carries a plist', False, 'missing %s' % plist))
        return rows, bundle
    rows.append(('bundle carries a plist', True, str(plist)))
    table = plistlib.loads(plist.read_bytes())
    rows.append(('plist name matches the directory',
                 table.get('CFBundleName') == name,
                 '%r vs %r' % (table.get('CFBundleName'), name)))
    executable = table.get('CFBundleExecutable') or ''
    rows.append(('executable name is a plain file name',
                 bool(executable) and '/' not in executable and ' ' not in executable,
                 executable or 'missing'))
    binary = bundle / executable
    rows.append(('executable is built', binary.exists(),
                 '%s %s' % (executable, 'present' if binary.exists() else 'absent')))
    identifier = table.get('CFBundleIdentifier') or ''
    rows.append(('identifier is reverse dns',
                 identifier.count('.') >= 2 and identifier.endswith(name),
                 identifier or 'missing'))
    # The plugin opens its device through a Vulkan driver it looks for beside its own image, so a
    # bundle without the library loads and then finds no GPU.
    driver = bundle / DRIVER
    rows.append(('the Vulkan driver sits beside the plugin', driver.exists(),
                 '%s %s' % (DRIVER, 'present' if driver.exists() else 'absent')))
    clients = bundle / CLIENTS
    rows.append(('the client allowlist is optional', True,
                 '%s %s' % (CLIENTS, 'present' if clients.exists() else 'absent, so every client is allowed')))
    return rows, bundle


def selftest():
    import tempfile
    name = 'NativeAdrenoMetal'
    with tempfile.TemporaryDirectory() as room:
        room = Path(room)
        bundle = room / (name + '.bundle')
        bundle.mkdir()
        table = {'CFBundleName': name, 'CFBundleExecutable': 'NativeAdrenoMetalPlugin',
                 'CFBundleIdentifier': 'com.unixnu.NativeAdrenoMetal', 'CFBundlePackageType': 'BNDL'}
        (bundle / 'Info.plist').write_bytes(plistlib.dumps(table))
        (bundle / 'NativeAdrenoMetalPlugin').write_bytes(b'\x00')
        (bundle / DRIVER).write_bytes(b'\x00')
        rows, _ = judge(room, bundle / 'Info.plist', name)
        assert all(ok for _, ok, _ in rows), [row for row in rows if not row[1]]

        # A directory named after anything else is not found, and the plist inside it does not help.
        wrong = room / ('Other.bundle')
        wrong.mkdir()
        shutil.copy(bundle / 'Info.plist', wrong / 'Info.plist')
        shutil.rmtree(bundle)
        rows, _ = judge(room, wrong / 'Info.plist', name)
        failed = [row[0] for row in rows if not row[1]]
        assert failed == ['bundle directory exists', 'bundle carries a plist'], failed

        # And a bundle without its binary loads as a name with nothing behind it.
        bundle.mkdir()
        shutil.copy(wrong / 'Info.plist', bundle / 'Info.plist')
        (bundle / DRIVER).write_bytes(b'\x00')
        rows, _ = judge(room, bundle / 'Info.plist', name)
        failed = [row[0] for row in rows if not row[1]]
        assert failed == ['executable is built'], failed

        # The driver is required on its own: a bundle with the binary and no driver loads and finds nothing.
        (bundle / 'NativeAdrenoMetalPlugin').write_bytes(b'\x00')
        (bundle / DRIVER).unlink()
        rows, _ = judge(room, bundle / 'Info.plist', name)
        failed = [row[0] for row in rows if not row[1]]
        assert failed == ['the Vulkan driver sits beside the plugin'], failed

        rows, _ = judge(room, bundle / 'Info.plist', None)
        assert rows[0][0] == 'the kernel names a plugin' and not rows[0][1], rows
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--write', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    name = plugin_name(SOURCE)
    if args.write and name:
        bundle = OUT / (name + '.bundle')
        bundle.mkdir(parents=True, exist_ok=True)
        shutil.copy(PLIST, bundle / 'Info.plist')
        print('laid out %s' % bundle)
    rows, bundle = judge(OUT, PLIST, name)
    failed = 0
    for check, ok, detail in rows:
        print('%-38s %-6s %s' % (check, 'ok' if ok else 'gap', detail))
        failed += 0 if ok else 1
    print('%d check(s), %d gap(s)' % (len(rows), failed))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
