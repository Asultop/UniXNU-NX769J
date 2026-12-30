#!/usr/bin/env python3
"""Pack the signed NativeMetal V2 bundle and nm-gpubench for iOS 27.

The probe uses the existing vktest launch label. The GPU addon and trust
module contain the arm64e plugin and probe signed by the native builder.
"""
import argparse
import plistlib
import re
import struct
import subprocess
import tempfile
import uuid
import zlib
from pathlib import Path


def pad(data):
    return data + bytes(-len(data) % 8)


def cdhash(path):
    detail = subprocess.run(['codesign', '--display', '--verbose=4', str(path)], capture_output=True, text=True, check=True).stderr
    return re.search(r'^CDHash=([a-f0-9]{40})$', detail, re.M)[1]


def inline(name, mode, data):
    encoded = name.encode() + b'\0'
    packed = zlib.compress(data, 9)
    return struct.pack('<IIQQ', len(encoded), mode, len(data), len(packed)) + pad(encoded) + pad(packed)


def verify_packed_files(body, entries):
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


def native_metal_v2_files(directory, clients=None, open_settings=False, main_owner_job=False):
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
    if main_owner_job:
        # main's boot-time bindfs admission checks this historical owner job
        # name before launchd starts. Keep it opt-in until the resident ramFS
        # path has device evidence for the full owner-daemon semantics.
        owner_job = plistlib.dumps(dict(
            Label='org.blu-sharky.adrenoprobed',
            ProgramArguments=['/private/var/ngpu/bin/vktest'],
            EnvironmentVariables=environment,
            RunAtLoad=False, Disabled=True, UserName='mobile', StandardOutPath='/dev/console',
            StandardErrorPath='/dev/console'))
        entries.append(('daemons/org.blu-sharky.adrenoprobed.plist', 0o644, owner_job))
    if open_settings:
        entries.append(('addons/NativeAdrenoMetal.ui-test', 0o644, b'Settings\n'))
    body = b''.join(inline(name, mode, data) for name, mode, data in entries)
    verify_packed_files(body, entries)
    return body, len(entries), [plugin, probe]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trust_in', type=Path)
    parser.add_argument('addon_out', type=Path)
    parser.add_argument('trust_out', type=Path)
    parser.add_argument('--open-settings', action='store_true',
                        help='after the NativeMetal probe, ask SpringBoard to open Settings')
    parser.add_argument('--nmv2', type=Path, required=True, metavar='SIGNED_DIR',
                        help='signed arm64e NativeMetal V2 bundle and probe directory')
    policy = parser.add_mutually_exclusive_group()
    policy.add_argument('--clients', help='executable names and optional @ios-apps selector')
    policy.add_argument('--system-clients', action='store_true',
                        help='admit all Metal clients through the service-scoped Sheng policy')
    parser.add_argument('--main-owner-job', action='store_true',
                        help='add main-branch org.blu-sharky.adrenoprobed owner job (experimental)')
    args = parser.parse_args()
    trust_in, addon_out, trust_out = args.trust_in, args.addon_out, args.trust_out
    try:
        body, count, executables = native_metal_v2_files(
            args.nmv2, '*' if args.system_clients else args.clients, args.open_settings,
            args.main_owner_job)
    except ValueError as exc:
        parser.error(str(exc))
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
