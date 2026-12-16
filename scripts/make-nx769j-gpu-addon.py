#!/usr/bin/env python3
"""Pack the NX769J GPU userland (scripts/build-nx769j-metal.sh output) into a GPU addon for the boot payload, and the trust bundle
that lets AMFI run it.

  make-nx769j-gpu-addon.py TRUST_IN ADDON_OUT TRUST_OUT [--clients NAME,... | --system-clients]
  make-nx769j-gpu-addon.py TRUST_IN ADDON_OUT TRUST_OUT --vktest-only SIGNED_DIR
  make-nx769j-gpu-addon.py TRUST_IN ADDON_OUT TRUST_OUT --nmv2 SIGNED_DIR [--clients NAME,...]

The addon is UniXNU's NGPUADD2 file (scripts/make-gpu-addon.py layout: "NGPUADD2", u32 count, u32 0, u64 total bytes; per file
u32 path bytes with its NUL, u32 mode, u64 size, u64 compressed size, the path padded to 8, the zlib stream padded to 8). The
kernel (zzy-native-gpu-addon-mount, boot-arg sheng-gpu-addon=1) writes each file to /private/var/ngpu/<path> and mounts
/private/var/ngpu/addons over /System/Library/Extensions, where Metal's discovery loads NativeAdrenoMetal.bundle:

  addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal, Info.plist, libvulkan_freedreno.dylib (Turnip, found next to the plugin)
  addons/NativeAdrenoMetal.bundle/_CodeSignature/CodeResources  signed resource manifest
  addons/NativeAdrenoMetal.clients   the processes the plugin gives a device to (default vktest,mtltest; backboardd is left out)
  bin/vktest, bin/mtltest             the test programs (nx769j-execswap runs vktest in place of /usr/sbin/bluetoothd)

TRUST_OUT is TRUST_IN (the owner trust bundle the payload already uses) with one more version-2 module holding the CDHashes of
the four executables (UniXNU scripts/trust-append-module.py layout)."""
import argparse
import hashlib
import plistlib
import re
import struct
import subprocess
import tempfile
import uuid
import zlib
from pathlib import Path

DEVICE = Path(__file__).resolve().parents[1]
OUT = DEVICE / '.cache/gpu-user/out'


def pad(data):
    return data + bytes(-len(data) % 8)


def cdhash(path):
    detail = subprocess.run(['codesign', '--display', '--verbose=4', str(path)], capture_output=True, text=True, check=True).stderr
    return re.search(r'^CDHash=([a-f0-9]{40})$', detail, re.M)[1]


def inline(name, mode, data):
    encoded = name.encode() + b'\0'
    packed = zlib.compress(data, 9)
    return struct.pack('<IIQQ', len(encoded), mode, len(data), len(packed)) + pad(encoded) + pad(packed)


def verify_products(paths):
    expected = {p.relative_to(OUT).as_posix() for p in paths}
    for line in (OUT / 'SHA256SUMS').read_text(encoding='utf-8').splitlines():
        digest, _, name = line.partition('  ')
        if name not in expected:
            raise SystemExit(f'unexpected or duplicate build product: {name}')
        if hashlib.sha256((OUT / name).read_bytes()).hexdigest() != digest:
            raise SystemExit(f'build digest mismatch: {name}')
        expected.remove(name)
    if expected:
        raise SystemExit(f'missing build digests: {sorted(expected)}')


def verify_packed_bundle(body, files):
    # Check the actual bytes to be installed, including the resource seal. Use only
    # destinations from the fixed table, never unpack an arbitrary archive path.
    with tempfile.TemporaryDirectory() as directory:
        at = 0
        for name, mode, path in files:
            n, permissions, size, packed = struct.unpack_from('<IIQQ', body, at)
            at += 24
            if body[at:at + n] != name.encode() + b'\0' or permissions != mode:
                raise SystemExit(f'addon entry mismatch: {name}')
            at += (n + 7) & ~7
            stream = zlib.decompressobj()
            data = stream.decompress(body[at:at + packed])
            at += (packed + 7) & ~7
            if not stream.eof or stream.unused_data or len(data) != size or data != path.read_bytes():
                raise SystemExit(f'addon data mismatch: {name}')
            destination = Path(directory) / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
            destination.chmod(mode)
        if at != len(body):
            raise SystemExit('unexpected trailing addon data')
        # The main executable depends on the plist and seal. Check it only once
        # the entire bundle has been reconstructed, regardless of archive order.
        for name, mode, _ in files:
            if mode == 0o755:
                subprocess.run(['codesign', '--verify', '--strict', str(Path(directory) / name)], check=True)
        bundle = Path(directory) / 'addons/NativeAdrenoMetal.bundle'
        subprocess.run(['codesign', '--verify', '--strict', str(bundle)], check=True)


def verify_metal_clients(probe, programs):
    # Check the signed executables, not the plist passed to the signer. A valid
    # signature alone did not allow the first AIR client to open SweetSurface.
    for program in programs:
        raw = subprocess.check_output(['codesign', '-d', '--entitlements', '-', '--xml', str(program)],
                                      stderr=subprocess.PIPE)
        classes = plistlib.loads(raw).get('com.apple.security.iokit-user-client-class')
        expected = ['AGXDeviceUserClient']
        if program.name == 'mtltest' and probe != 'blit':
            expected.append('IOSurfaceRootUserClient')
        if not isinstance(classes, list) or sorted(classes) != sorted(expected):
            raise SystemExit(f'{program.name}: expected signed user clients {expected!r}, got {classes!r}')


def metal_files(clients):
    missing = [p for p in ('backboardd', 'SpringBoard') if p not in clients.split(',')]
    if missing:
        print('Metal allowlist excludes %s. Use --system-clients for the four-client trial.'
              % ', '.join(missing))
    bundle = OUT / 'NativeAdrenoMetal.bundle'
    executables = [bundle / 'NativeAdrenoMetal', bundle / 'libvulkan_freedreno.dylib', OUT / 'vktest', OUT / 'mtltest']
    files = [
        ('addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal', 0o755, executables[0]),
        ('addons/NativeAdrenoMetal.bundle/Info.plist', 0o644, bundle / 'Info.plist'),
        ('addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib', 0o755, executables[1]),
        ('addons/NativeAdrenoMetal.bundle/_CodeSignature/CodeResources', 0o644, bundle / '_CodeSignature/CodeResources'),
        ('bin/vktest', 0o755, executables[2]),
        ('bin/mtltest', 0o755, executables[3]),
    ]
    products = [path for _, _, path in files] + [OUT / 'PROVENANCE']
    for path in products + [OUT / 'SHA256SUMS']:
        if not path.is_file():
            raise SystemExit(f'missing {path}: run scripts/build-nx769j-metal.sh first')
    verify_products(products)
    probe = plistlib.loads((bundle / 'Info.plist').read_bytes()).get('NX769JProbe')
    if probe not in ('full', 'blit', 'air', 'xproc', 'stream', 'quartz'):
        raise SystemExit('missing or invalid Metal probe kind')
    verify_metal_clients(probe, [OUT / 'vktest', OUT / 'mtltest'])
    body = b''.join(inline(name, mode, path.read_bytes()) for name, mode, path in files)
    verify_packed_bundle(body, files)
    body += inline('addons/NativeAdrenoMetal.clients', 0o644, (clients.replace(',', '\n') + '\n').encode())
    # The package carries its own description so a later reader can tell what it was built with
    # without the build log.
    body += inline('addons/NativeAdrenoMetal.manifest', 0o644,
                   ('format NGPUADD2\nbundle NativeAdrenoMetal\nprobe %s\nclients %s\ncompositor %s\n'
                    % (probe, clients, 'missing' if missing else 'present')).encode())
    count = len(files) + 2
    return body, count, executables

def verify_packed_files(body, entries):
    # Like verify_packed_bundle, for callers that generate files in memory.
    with tempfile.TemporaryDirectory() as directory:
        at = 0
        for name, mode, data in entries:
            n, permissions, size, packed = struct.unpack_from('<IIQQ', body, at)
            at += 24
            if body[at:at + n] != name.encode() + b'\0' or permissions != mode:
                raise SystemExit(f'addon entry mismatch: {name}')
            at += (n + 7) & ~7
            stream = zlib.decompressobj()
            out = stream.decompress(body[at:at + packed])
            at += (packed + 7) & ~7
            if not stream.eof or stream.unused_data or len(out) != size or out != data:
                raise SystemExit(f'addon data mismatch: {name}')
            destination = Path(directory) / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(out)
            destination.chmod(mode)
        if at != len(body):
            raise SystemExit('unexpected trailing addon data')
        for name, mode, _ in entries:
            if mode == 0o755:
                subprocess.run(['codesign', '--verify', '--strict', str(Path(directory) / name)], check=True)
        bundle = Path(directory) / 'addons/NativeAdrenoMetal.bundle'
        subprocess.run(['codesign', '--verify', '--strict', str(bundle)], check=True)


def native_metal_clients(extra=None):
    names = ['vktest']
    if extra is not None:
        if extra == '*':
            return ['*']
        for name in extra.split(','):
            if name != '@ios-apps' and not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}', name):
                raise ValueError(f'invalid NativeMetal executable name: {name!r}')
            if name not in names:
                names.append(name)
    if sum(len(name) + 1 for name in names) > 1024:
        raise ValueError('NativeMetal client file exceeds the 1024-byte plugin limit')
    return names


def native_metal_v2_files(directory, clients=None, open_settings=False):
    names = native_metal_clients(clients)
    # NativeMetal V2 is an arm64e iOS 27 build. The signed input directory is flat:
    # NativeAdrenoMetal.bundle/ (executable, Info.plist, _CodeSignature/CodeResources)
    # and vktest (nm-gpubench renamed so the kernel's existing job trace matches it).
    directory = directory.resolve()
    bundle = directory / 'NativeAdrenoMetal.bundle'
    plugin = bundle / 'NativeAdrenoMetal'
    plist_path = bundle / 'Info.plist'
    seal = bundle / '_CodeSignature/CodeResources'
    probe = directory / 'vktest'
    for path in (plugin, plist_path, seal, probe):
        if not path.is_file():
            raise SystemExit(f'missing signed NativeMetal V2 input: {path}')
    for path in (bundle, probe):
        subprocess.run(['codesign', '--verify', '--strict', str(path)], check=True)
    for path in (plugin, probe):
        archs = subprocess.check_output(['lipo', '-archs', str(path)], text=True).split()
        if archs != ['arm64e']:
            raise SystemExit(f'{path.name}: expected arm64e, got {archs!r}')
    info = plistlib.loads(plist_path.read_bytes())
    expected = {'CFBundleName': 'NativeAdrenoMetal', 'CFBundleExecutable': 'NativeAdrenoMetal',
                'NSPrincipalClass': 'NativeAdrenoMetalDevice',
                'MetalPluginClassName': 'NativeAdrenoMetalDevice'}
    for key, want in expected.items():
        if info.get(key) != want:
            raise SystemExit(f'{plist_path}: {key} must be {want!r}, got {info.get(key)!r}')
    raw = subprocess.check_output(['codesign', '-d', '--entitlements', '-', '--xml', str(probe)],
                                  stderr=subprocess.PIPE)
    entitlements = plistlib.loads(raw)
    if entitlements.get('com.apple.private.security.no-container') is not True:
        raise SystemExit('vktest: missing com.apple.private.security.no-container')
    if entitlements.get('com.apple.private.memorystatus') is not True:
        raise SystemExit('vktest: missing memorystatus entitlement for the probe budget')
    classes = entitlements.get('com.apple.security.iokit-user-client-class') or []
    required = {'AGXDeviceUserClient', 'IOSurfaceRootUserClient'}
    if not required.issubset(set(classes)):
        raise SystemExit(f'vktest: expected signed user clients {sorted(required)!r}, got {classes!r}')
    label = 'org.unixnu.nx769j.vktest'
    environment = {'NM_GPU_TIMESTAMPS': '1'}
    if open_settings:
        if entitlements.get('com.apple.springboard.launchapplications') is not True:
            raise SystemExit('vktest: missing application-launch entitlement for Settings smoke')
        environment['NXNM_OPEN_SETTINGS'] = '1'
    job = plistlib.dumps(dict(
        Label=label,
        ProgramArguments=['/private/var/ngpu/bin/vktest'],
        EnvironmentVariables=environment,
        RunAtLoad=True, UserName='mobile', StandardOutPath='/dev/console',
        StandardErrorPath='/dev/console'))
    entries = [
        ('addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal', 0o755, plugin.read_bytes()),
        ('addons/NativeAdrenoMetal.bundle/Info.plist', 0o644, plist_path.read_bytes()),
        ('addons/NativeAdrenoMetal.bundle/_CodeSignature/CodeResources', 0o644, seal.read_bytes()),
        ('addons/NativeAdrenoMetal.publish', 0o644, b'NativeMetalV2 iOS27\n'),
        ('addons/NativeAdrenoMetal.clients', 0o644, ('\n'.join(names) + '\n').encode()),
        ('bin/vktest', 0o755, probe.read_bytes()),
        (f'daemons/{label}.plist', 0o644, job),
        ('addons/NativeAdrenoMetal.manifest', 0o644,
         ('format NGPUADD2\nbackend NativeMetalV2\nabi 2\nbundle NativeAdrenoMetal\n'
          'probe nm-gpubench\nclients ' + ','.join(names) + '\n').encode()),
    ]
    if open_settings:
        entries.append(('addons/NativeAdrenoMetal.ui-test', 0o644, b'Settings\n'))
    body = b''.join(inline(name, mode, data) for name, mode, data in entries)
    verify_packed_files(body, entries)
    return body, len(entries), [plugin, probe]


def vulkan_files(directory):
    client = directory / 'vktest'
    library = directory / 'libvulkan_freedreno.dylib'
    for binary in (client, library):
        subprocess.run(['codesign', '--verify', '--strict', str(binary)], check=True)
    # Both clients load the same library through the Extensions mount. Reject an old
    # standalone probe before building an addon that cannot satisfy its dlopen.
    driver = 'NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib'
    program = client.read_bytes()
    if f'/System/Library/Extensions/{driver}\0'.encode() not in program:
        raise SystemExit('vktest does not reference the bundled Turnip library; rebuild it with build-nx769j-vktest.sh')
    label = 'org.unixnu.nx769j.vktest'
    job = plistlib.dumps(dict(Label=label, ProgramArguments=['/private/var/ngpu/bin/vktest'],
                              RunAtLoad=True, UserName='mobile', StandardOutPath='/dev/console',
                              StandardErrorPath='/dev/console'))
    entries = [('bin/vktest', 0o755, program),
               (f'addons/{driver}', 0o755, library.read_bytes()),
               (f'daemons/{label}.plist', 0o644, job)]
    return b''.join(inline(*entry) for entry in entries), len(entries), [client, library]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trust_in', type=Path)
    parser.add_argument('addon_out', type=Path)
    parser.add_argument('trust_out', type=Path)
    parser.add_argument('--open-settings', action='store_true',
                        help='after the NativeMetal probe, ask SpringBoard to open Settings')
    parser.add_argument('--system-clients', action='store_true',
                        help='admit all Metal clients through the service-scoped Sheng policy')
    mode = parser.add_mutually_exclusive_group()
    clients = 'vktest,mtltest'
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--clients', help='executable names and optional @ios-apps selector (NMV2 always includes vktest)')
    mode.add_argument('--vktest-only', type=Path, metavar='SIGNED_DIR')
    mode.add_argument('--nmv2', type=Path, metavar='SIGNED_DIR',
                      help='signed arm64e NativeMetal V2 bundle plus vktest probe directory')
    args = parser.parse_args()
    if args.open_settings and args.nmv2 is None:
        parser.error('--open-settings requires --nmv2')
    trust_in, addon_out, trust_out = args.trust_in, args.addon_out, args.trust_out
    if args.vktest_only is not None:
        if args.clients is not None or args.system_clients:
            parser.error('--vktest-only does not include a Metal plugin')
        body, count, executables = vulkan_files(args.vktest_only)
    elif args.nmv2 is not None:
        if args.system_clients:
            if args.clients is not None:
                parser.error('--system-clients cannot be combined with --clients')
            args.clients = '*'
        try:
            body, count, executables = native_metal_v2_files(args.nmv2, args.clients, args.open_settings)
        except ValueError as exc:
            parser.error(str(exc))
    else:
        if args.system_clients:
            clients += ',backboardd,SpringBoard'
        body, count, executables = metal_files(clients if args.clients is None else args.clients)
    Path(addon_out).write_bytes(b'NGPUADD2' + struct.pack('<IIQ', count, 0, 24 + len(body)) + body)

    data = trust_in.read_bytes()
    n = struct.unpack_from('<I', data)[0]
    starts = list(struct.unpack_from(f'<{n}I', data, 4)) + [len(data)]
    modules = [data[starts[i]:starts[i + 1]] for i in range(n)]
    hashes = sorted({bytes.fromhex(cdhash(p)) for p in executables})
    ident = uuid.uuid5(uuid.NAMESPACE_URL, 'org.unixnu.nx769j.gpu:' + ''.join(h.hex() for h in hashes)).bytes
    modules.append(struct.pack('<I16sI', 2, ident, len(hashes)) + b''.join(h + bytes([2, 0, 0, 0]) for h in hashes))
    cursor, offsets = 4 + 4 * len(modules), []
    for m in modules:
        offsets.append(cursor)
        cursor += len(m)
    Path(trust_out).write_bytes(struct.pack('<I', len(modules)) + struct.pack(f'<{len(modules)}I', *offsets) + b''.join(modules))
    print(f'addon {addon_out}: {count} files; trust {trust_out}: {len(modules)} modules, owner GPU module',
          ' '.join(h.hex() for h in hashes))


if __name__ == '__main__':
    main()
