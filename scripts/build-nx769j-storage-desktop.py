#!/usr/bin/env python3
"""Prepare a fresh, volatile 24A446 SpringBoard test volume on macOS."""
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
BUILD = '24A446'
VOLUME = '8B08A137-2902-40D5-8DC1-44B8F570ABB8'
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


def preferences(mount, volume, *, write, lite=False):
    if (volume['VolumeName'] != 'OwnerData' or volume['VolumeUUID'] != VOLUME or
            volume.get('APFSVolumeRoles') or volume['Writable'] != write):
        raise ValueError('Expected the roleless D94AP RAM test volume')
    for domain, values in PROFILE.items():
        install(mount, 'mobile/Library/Preferences', domain + '.plist', values,
                501, 0o600, plistlib.FMT_BINARY, write)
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


def build(unixnu, source, output, *, lite=False, wallpapers=None):
    if output.exists():
        raise FileExistsError(output)
    if source.stat().st_size != 1155184:
        raise ValueError('Unexpected packed test seed size')
    blob = source.read_bytes()
    if hashlib.sha256(blob).hexdigest() != BASE_SHA256:
        raise ValueError('Expected the original NX769J 24A446 RAM seed')
    packer = runpy.run_path(str(unixnu / 'drivers/DarwinBoot/Test/packed_ramdisk.py'))
    size, extents = packer['regions'](blob)
    if size != 1 << 30:
        raise ValueError('Expected 1 GiB RAM Data')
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
        for readonly in (False, True):
            with attach(disk, mount, raw=True, readonly=readonly) as volume:
                preferences(mount, volume, write=not readonly, lite=lite)
                if overlay:
                    wallpaper = install_wallpaper(mount, overlay, not readonly)
        metadata = packer['pack'](disk, result)
        os.link(result, output)
    return dict(metadata, build=BUILD, uuid=VOLUME, base_sha256=BASE_SHA256, preferences=list(PROFILE),
                disabled=['com.apple.' + job for job in LITE_JOBS] if lite else [], wallpaper=wallpaper)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--unixnu', required=True, type=Path)
    cli.add_argument('--source', required=True, type=Path, help='original packed 24A446 test seed')
    cli.add_argument('--output', required=True, type=Path, help='new DBRDISK1 image')
    cli.add_argument('--lite', action='store_true', help='omit unused services on the RAM diagnostic boot')
    cli.add_argument('--wallpapers', type=Path, help='24A446 iOS_17~iphone.wallpaperCollection/Wallpapers')
    args = cli.parse_args()
    if getattr(os, 'geteuid', lambda: None)() != 0:
        cli.error('Run on the build Mac as root to retain iOS ownership')
    print(json.dumps(build(args.unixnu, args.source, args.output, lite=args.lite, wallpapers=args.wallpapers), indent=2))
