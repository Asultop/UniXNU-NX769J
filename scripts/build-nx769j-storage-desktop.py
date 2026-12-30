#!/usr/bin/env python3
"""Prepare a volatile test seed or a separate 24A446 direct Data staging copy on macOS."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import runpy
import stat
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zlib

attach = runpy.run_path(str(Path(__file__).with_name('build-owned-data-seed.py')))['attach']
SETTINGS_BUILD = runpy.run_path(str(Path(__file__).with_name('build-nx769j-settings-compat.py')))
ROOT_BUILD = runpy.run_path(str(Path(__file__).with_name('build-nx769j-root.py')))
BUILD = '24A446'
SETTINGS_DIR = 'nx769j-settings'
SETTINGS_NAME = SETTINGS_BUILD['OUTPUT_NAME']
SETTINGS_INSTALL_PATH = SETTINGS_BUILD['INSTALL_NAME']
SETTINGS_INJECT_LINE = SETTINGS_BUILD['INJECT_LINE']
VOLUME = ROOT_BUILD['DIRECT_VOLUME']
# Only the clean, unprovisioned test seed used in runs 1-17.
BASE_SHA256 = '0e9d8ef06ca5051bdaf4082608ba2119bc012d0fdefa577dad6ee55bd20f6f56'
WALLPAPERS_SHA256 = '3e662ecec5ed67910a479a16a27d79ae7691631d070efab9a904ae2e153ed0eb'

# UniXNU seed-data-skip-setup.py and houji r66, limited to first-run UI,
# migration and display preferences. Leave watchdog and management policy alone.
PROFILE = {
    'com.apple.migration': {
        'LastSystemVersion': BUILD,
        'DMUserDataDisposition': {'SyntheticDidUpgrade': False, 'buildVersion': BUILD},
    },
    'com.apple.purplebuddy': {
        'SetupDone': True, 'SetupFinishedAllSteps': True, 'SetupVersion': 11,
        'daemonizeNeedsToRun': False,
    },
    'com.apple.purplebuddy.notbackedup': {
        key: False for key in ('ShouldRunDiagnosticsMiniBuddy', 'ShouldRunHSA2MiniBuddy',
                              'ShouldRunKeychainSyncMiniBuddy', 'ShouldRunMesaMiniBuddy',
                              'ShouldRunPaymentMiniBuddy', 'ShouldRunStandardMiniBuddy', 'SilentICDPUpgrade')
    },
    'com.apple.springboard': {
        'SBDisableAutoDim': True, 'SBDontDimOrLockOnAC': True, 'SBDisableIdleSleep': True,
    },
}

# A subset of sheng and houji BootWatchdogPolicy.c, matched by Label in
# the 24A446 D94AP LaunchDaemons. Keep iconservicesagent and thermalmonitord.
LITE_JOBS = ('identityservicesd', 'locationd', 'CommCenter', 'cameracaptured',
             'coreduetd', 'duetexpertd', 'photoanalysisd', 'mediaanalysisd',
             'biomesyncd', 'modelcatalogd', 'siriactionsd', 'siriinferenced',
             'siriknowledged', 'passd', 'perfpowermetricd', 'PerfPowerServices')


# Resident RAMFS imports the same group list before the first MCM launch.
# The shared parent belongs to root. Each group and its caches belong to mobile.
SYSTEM_GROUP_NAMES = tuple('systemgroup.com.apple.' + name
                           for name in ROOT_BUILD['USERLAND_SYSTEM_GROUP_NAMES'])
SYSTEM_GROUP_DIRS = tuple((path, 0 if path == 'containers/Shared/SystemGroup' else 501, 0o755)
                          for path in ROOT_BUILD['USERLAND_SYSTEM_GROUPS'])


def install(mount, folder, name, values, owner, mode, fmt, write):
    parent = mount
    for part in folder.split('/'):
        parent = parent / part
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or (info.st_uid, info.st_gid) != (owner, owner):
            raise ValueError(f'Unexpected directory type or ownership at {parent}')
    path = parent / name
    data = plistlib.dumps(values, fmt=fmt)
    if write:
        with path.open('xb') as f:
            f.write(data)
            os.fchmod(f.fileno(), mode)
            os.fchown(f.fileno(), owner, owner)
    info = path.lstat()
    if (info.st_mode != (stat.S_IFREG | mode) or (info.st_uid, info.st_gid) != (owner, owner) or
            path.read_bytes() != data):
        raise ValueError(f'Incorrect plist bytes or ownership at {path}')


def system_groups(mount, write):
    """Create and verify the houji-aligned SystemGroup parent on writable Data."""
    created = []
    can_own = os.name != 'posix' or os.geteuid() == 0
    for relative, owner, mode in SYSTEM_GROUP_DIRS:
        path = mount / relative
        exists = path.exists()
        if not exists and not write:
            raise ValueError(f'Missing system-group directory at {path}')
        if not exists:
            path.mkdir(parents=True)
            created.append(relative)
        if write:
            os.chmod(path, mode)
            if can_own and hasattr(os, 'chown'):
                os.chown(path, owner, owner)
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(f'Unexpected system-group type at {path}')
        if os.name == 'posix' and can_own and (
                (info.st_mode & 0o777) != mode or
                (info.st_uid, info.st_gid) != (owner, owner)):
            raise ValueError(f'Incorrect system-group metadata at {path}')
    return {
        'root': '/private/var/containers/Shared/SystemGroup',
        'directories': [relative for relative, _, _ in SYSTEM_GROUP_DIRS],
        'created': created,
    }


def preferences(mount, volume, *, write, lite=False, direct=False):
    roles = volume.get('APFSVolumeRoles') or []
    # macOS may omit APFSVolumeRoles when attaching a raw iOS APFS carrier.
    # Direct NX769J uses the fixed OwnerData UUID and selects Data by board
    # policy, matching Houji's UUID-based mount rather than trusting this hint.
    direct_role = direct and (not roles or roles == ['Data'])
    ram_role = not direct and not roles
    if (volume['VolumeName'] != 'OwnerData' or volume['VolumeUUID'] != VOLUME or
            not (direct_role or ram_role) or volume['Writable'] != write):
        raise ValueError('Expected direct OwnerData with stable UUID' if direct else
                         'Expected the roleless D94AP RAM test volume')
    for domain, values in PROFILE.items():
        install(mount, 'mobile/Library/Preferences', domain + '.plist', values,
                501, 0o600, plistlib.FMT_BINARY, write and not direct)
    if lite:
        jobs = {'com.apple.' + job: True for job in LITE_JOBS}
        install(mount, 'db/com.apple.xpc.launchd', 'disabled.plist', jobs,
                0, 0o644, plistlib.FMT_XML, write)


def wallpaper_files(root):
    """Accept the exact 24A446 iPhone collection from the owner's OS image."""
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError('Expected a Wallpapers directory')
    files = {}
    digest = hashlib.sha256()
    for path in sorted(root.rglob('*'), key=lambda p: p.relative_to(root).as_posix()):
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            raise ValueError(f'Unexpected wallpaper file type at {path}')
        relative = path.relative_to(root)
        data = path.read_bytes()
        digest.update(relative.as_posix().encode() + b'\0' + hashlib.sha256(data).digest())
        files[relative] = data
    if digest.hexdigest() != WALLPAPERS_SHA256:
        raise ValueError('Expected all five original D94AP 7565 variants')
    return files


def check_png(data, *, floating):
    """Check the non-interlaced RGB(A) output we request from sips, not just its signature."""
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('Invalid PNG signature')
    pos, compressed = 8, bytearray()
    while pos + 12 <= len(data):
        size, kind = struct.unpack_from('>I4s', data, pos)
        end = pos + 8 + size
        if end + 4 > len(data) or zlib.crc32(data[pos + 4:end]) != struct.unpack_from('>I', data, end)[0]:
            raise ValueError('Invalid PNG length or CRC')
        if pos == 8:
            if kind != b'IHDR' or size != 13:
                raise ValueError('Missing PNG header')
            w, h, bits, color, method, filtering, interlace = struct.unpack_from('>IIBBBBB', data, pos + 8)
            if (not w or not h or max(w, h) > (1024 if floating else 2480) or bits != 8 or
                    color not in (2, 6) or (floating and color != 6) or method or filtering or interlace):
                raise ValueError('Unsupported PNG geometry, format or alpha')
        elif kind == b'IDAT':
            compressed.extend(data[pos + 8:end])
        elif kind == b'IEND':
            if size or end + 4 != len(data) or not compressed:
                raise ValueError('Invalid PNG end')
            row = 1 + w * (4 if color == 6 else 3)
            decoder = zlib.decompressobj()
            try:
                raw = decoder.decompress(compressed, row * h + 1)
            except zlib.error as error:
                raise ValueError('Invalid PNG image data') from error
            if not decoder.eof or decoder.unused_data or len(raw) != row * h or max(raw[::row]) > 4:
                raise ValueError('Invalid PNG scanlines')
            return
        elif kind == b'IHDR':
            raise ValueError('Duplicate PNG header')
        pos = end + 4
    raise ValueError('Incomplete PNG')


def check_layers(files):
    # The kernel mounts individual .ca folders. No cross-folder references.
    expected = {name for name in files if name.suffix == '.png'}
    used = set()
    for name, data in files.items():
        if name.name != 'main.caml':
            continue
        for element in ET.fromstring(data).iter():
            if 'src' not in element.attrib:
                continue
            src = element.attrib['src']
            if not src or Path(src).name != src or name.parent / src not in expected:
                raise ValueError(f'Unresolved CAML image {src!r} in {name}')
            used.add(name.parent / src)
    if not used or used != expected:
        raise ValueError('CAML and PNG inventory differ')


def wallpaper_overlay(root, work):
    # Follow sheng's CAML layout. Decode once per distinct image and keep the
    # full background resolution up to the panel edge. Bound floating layers
    # for the 128 MiB payload and the software compositor.
    files = wallpaper_files(root)
    output = {name: data for name, data in files.items() if name.suffix != '.HEIC'}
    converted = {}
    for name, image in files.items():
        if name.suffix != '.HEIC':
            continue
        layer = name.parent.parent
        caml = layer / 'main.caml'
        png = name.stem.replace(' ', '-') + '.png'
        old = ('assets/' + name.name.replace(' ', '%20')).encode()
        content = output[caml]
        if old not in content:
            raise ValueError(f'Unreferenced image {name}')
        output[caml] = content.replace(old, png.encode())
        key = hashlib.sha256(image).hexdigest()
        if key not in converted:
            src, dst = work / (key + '.HEIC'), work / (key + '.png')
            src.write_bytes(image)
            edge = '2480' if '_Background-' in layer.name else '1024'
            subprocess.run(['/usr/bin/sips', '-Z', edge, '-s', 'format', 'png', str(src), '--out', str(dst)],
                           check=True, stdout=subprocess.DEVNULL)
            data = dst.read_bytes()
            check_png(data, floating='_Floating-' in layer.name)
            converted[key] = data
        output[layer / png] = converted[key]
    if len(converted) != 13 or any(b'.HEIC' in data for name, data in output.items() if name.name == 'main.caml'):
        raise ValueError('Incomplete 7565 conversion')
    check_layers(output)
    return output


def install_wallpaper(mount, files, write):
    target = mount / 'nx769j-wallpaper'
    if write:
        target.mkdir()
        target.chmod(0o755)
    directories = {target}
    first = {}
    for relative, data in files.items():
        parent = target
        for part in relative.parts[:-1]:
            parent /= part
            if parent not in directories:
                if write:
                    parent.mkdir()
                    parent.chmod(0o755)
                directories.add(parent)
        path = target / relative
        key = hashlib.sha256(data).digest()
        if write:
            if key in first:
                os.link(first[key], path)
            else:
                with path.open('xb') as f:
                    f.write(data)
                    os.fchmod(f.fileno(), 0o644)
        info = path.lstat()
        if (info.st_mode != (stat.S_IFREG | 0o644) or (info.st_uid, info.st_gid) != (0, 0) or
                path.read_bytes() != data or (key in first and not path.samefile(first[key]))):
            raise ValueError(f'Incorrect wallpaper at {path}')
        first[key] = path
    for folder in directories:
        info = folder.lstat()
        if info.st_mode != (stat.S_IFDIR | 0o755) or (info.st_uid, info.st_gid) != (0, 0):
            raise ValueError(f'Incorrect wallpaper directory at {folder}')
    return dict(source_sha256=WALLPAPERS_SHA256, files=len(files), unique=len(first),
                bytes=sum(p.stat().st_size for p in first.values()))


def settings_manifest(path):
    """Validate the arm64e Settings dylib before it enters the Data volume."""
    report = SETTINGS_BUILD['validate_dylib'](path)
    data = path.read_bytes()
    if report['install_name'] != SETTINGS_INSTALL_PATH:
        raise ValueError('Settings dylib has the wrong install name')
    return dict(report, path=SETTINGS_INSTALL_PATH, data_relative_path=SETTINGS_INSTALL_PATH,
                sha256=hashlib.sha256(data).hexdigest(), data=data,
                inject_line=SETTINGS_INJECT_LINE, loading_verified=False)


def install_settings(mount, settings, write):
    """Stage the Preferences dylib on the writable Data root used by /private/var."""
    folder = mount / SETTINGS_DIR
    if write:
        folder.mkdir()
        folder.chmod(0o755)
    elif not folder.is_dir():
        raise ValueError(f'Missing Settings directory at {folder}')
    directory = folder.lstat()
    if (directory.st_mode != (stat.S_IFDIR | 0o755) or
            (directory.st_uid, directory.st_gid) != (0, 0)):
        raise ValueError(f'Incorrect Settings directory at {folder}')
    dylib = folder / SETTINGS_NAME
    config = folder / 'inject.conf'
    if write:
        for target, data, mode in ((dylib, settings['data'], 0o755),
                                   (config, (SETTINGS_INJECT_LINE + '\n').encode('ascii'), 0o644)):
            with target.open('xb') as stream:
                stream.write(data)
                os.fchmod(stream.fileno(), mode)
                os.fchown(stream.fileno(), 0, 0)
    for target, data, mode in ((dylib, settings['data'], 0o755),
                               (config, (SETTINGS_INJECT_LINE + '\n').encode('ascii'), 0o644)):
        info = target.lstat()
        if (info.st_mode != (stat.S_IFREG | mode) or
                (info.st_uid, info.st_gid) != (0, 0) or
                target.read_bytes() != data):
            raise ValueError(f'Incorrect Settings payload at {target}')
    return {
        'path': SETTINGS_INSTALL_PATH,
        'data_relative_path': f'/private/var/{SETTINGS_DIR}/{SETTINGS_NAME}',
        'bootstrap_config': f'/private/var/{SETTINGS_DIR}/inject.conf',
        'sha256': settings['sha256'],
        'bytes': len(settings['data']),
        'inject_line': SETTINGS_INJECT_LINE,
        'loading_verified': False,
    }


def build(unixnu, source, output, *, lite=False, wallpapers=None, settings_dylib=None, direct=False):
    if output.exists():
        raise FileExistsError(output)
    settings = settings_manifest(settings_dylib) if settings_dylib else None
    if direct and (lite or not wallpapers):
        raise ValueError('--direct needs --wallpapers and does not support --lite')
    if source.stat().st_size != (24014992 if direct else 1155184):
        raise ValueError('Unexpected packed test seed size')
    blob = source.read_bytes()
    base = ROOT_BUILD['DIRECT_SEED'] if direct else BASE_SHA256
    if hashlib.sha256(blob).hexdigest() != base:
        raise ValueError('Expected the original NX769J 24A446 seed for the selected mode')
    packer = runpy.run_path(str(unixnu / 'drivers/DarwinBoot/Test/packed_ramdisk.py'))
    size, extents = packer['regions'](blob)
    if size != (ROOT_BUILD['DIRECT_BYTES'] if direct else 1 << 30):
        raise ValueError('Unexpected Data seed geometry')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp).resolve()
        overlay = wallpaper_overlay(wallpapers, work) if wallpapers else None
        wallpaper = None
        disk, mount, result = work / 'test.raw', work / 'mnt', work / 'test.dbr'
        mount.mkdir()
        with disk.open('xb') as f:
            f.truncate(size)
            for offset, data in extents:
                f.seek(offset)
                f.write(data)
        # The pinned direct seed already has preferences, wallpapers and the Data role.
        # Never attach a device or an existing user volume. Edit only this private copy.
        wallpaper = None
        settings_report = None
        groups_report = None
        # Always use a write/readback pair. Direct mode still never rewrites the
        # existing preferences or wallpaper payloads, but it can add the missing
        # system-group skeleton without changing the Data window.
        for readonly in (False, True):
            with attach(disk, mount, raw=True, readonly=readonly) as volume:
                preferences(mount, volume, write=not readonly, lite=lite, direct=direct)
                groups_report = system_groups(mount, not readonly)
                if overlay:
                    wallpaper = install_wallpaper(mount, overlay, not readonly and not direct)
                settings_report = install_settings(mount, settings, not readonly) if settings else None
        if direct:
            result = disk
            metadata = dict(format='raw', bytes=size, apfs_role='Data')
        else:
            metadata = packer['pack'](disk, result)
        with result.open('rb') as stream:
            data_sha256 = (ROOT_BUILD['inspect_direct_image'](stream) if direct else
                           hashlib.file_digest(stream, 'sha256').hexdigest())
        os.link(result, output)
    return dict(metadata, build=BUILD, uuid=VOLUME, base_sha256=base,
                data_sha256=data_sha256, preferences=list(PROFILE),
                disabled=['com.apple.' + job for job in LITE_JOBS] if lite else [],
                wallpaper=wallpaper, settings=settings_report, system_groups=groups_report)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--unixnu', required=True, type=Path)
    cli.add_argument('--source', required=True, type=Path, help='original packed 24A446 test seed')
    cli.add_argument('--output', required=True, type=Path, help='new DBRDISK1 image or --direct raw copy')
    cli.add_argument('--direct', action='store_true', help='stage the pinned 4 GiB Data seed offline')
    cli.add_argument('--lite', action='store_true', help='omit unused services on the RAM diagnostic boot')
    cli.add_argument('--wallpapers', type=Path, help='24A446 iOS_17~iphone.wallpaperCollection/Wallpapers')
    cli.add_argument('--settings-dylib', type=Path,
                     help='built libnx769j_settings_compat.dylib to stage under /private/var')
    args = cli.parse_args()
    if getattr(os, 'geteuid', lambda: None)() != 0:
        cli.error('Run on the build Mac as root to retain iOS ownership')
    print(json.dumps(build(args.unixnu, args.source, args.output, lite=args.lite, wallpapers=args.wallpapers,
                           settings_dylib=args.settings_dylib, direct=args.direct), indent=2))
