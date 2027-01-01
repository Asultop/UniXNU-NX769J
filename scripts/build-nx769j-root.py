#!/usr/bin/env python3
"""Build and verify the 24A446 read-only unixnu image on the host. No device access."""
import argparse
import hashlib
import os
import json
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
import uuid

DEVICE = Path(__file__).resolve().parents[1]
PROFILE = 'ios-27.0.1-24A446'
NAMES = ('OS', 'SystemOS')
# A writable APFS Data window lives in the same partition but not in the root
# manifest: the manifest is a signed description of read-only windows, and a
# window that is written on every boot cannot carry a build-time digest.
DATA = 'Data'
DATA_MINIMUM = 8 << 30
DIRECT_BYTES = 4 << 30
DIRECT_FIRST = 120856320
DIRECT_VOLUME = '8B08A137-2902-40D5-8DC1-44B8F570ABB8'
DIRECT_CONTAINER = '5870BAE7-7AD4-4782-A1D7-9AB483B98882'
DIRECT_SEED = '308b245a0d31d120b14c167a55fc6e132442bdaaea5392a5409bf75b4086cbdd'
ROOT_GUARD = 1024 * 4096  # nx_owner::geometry
MIB = 1 << 20
HEADER = 544


def require(ok, why):
    if not ok:
        raise ValueError(why)


USERLAND_PREFERENCES = (
    "com.apple.migration",
    "com.apple.purplebuddy",
    "com.apple.purplebuddy.notbackedup",
    "com.apple.springboard",
)
USERLAND_WALLPAPER_SHA256 = "3e662ecec5ed67910a479a16a27d79ae7691631d070efab9a904ae2e153ed0eb"
USERLAND_SETTINGS_PATH = "/private/var/nx769j-settings/libnx769j_settings_compat.dylib"
# The NX769J launchd graph reaches group consumers before MCM creates concrete
# directories. These are the groups named by the R38 hardware CDC capture.
USERLAND_SYSTEM_GROUP_NAMES = (
    "mobilegestaltcache",
    "DeviceActivity",
    "ReportMemoryException",
    "accessorysetupkit",
    "appstored",
    "cfpreferences.managed",
    "configurationprofiles",
    "coreanalytics",
    "geod",
    "icloud.findmydevice.managed",
    "icloud.ifccd",
    "icloud.searchpartyd.sharedsettings",
    "iconservices",
    "installcoordinationd",
    "logd_helper.FTABHarvest",
    "lsd.iconscache",
    "managedsettings",
    "media.books.managed",
    "mobileactivationd",
    "mobiletimerd",
    "nearbyd.datastore",
    "nsurlstoragedresources",
    "osanalytics",
    "pisco.suinfo",
    "safetyalerts",
    "sharedpclogging",
)
USERLAND_SYSTEM_GROUPS = (
    "containers/Shared/SystemGroup",
    *(entry for name in USERLAND_SYSTEM_GROUP_NAMES for entry in (
        f"containers/Shared/SystemGroup/systemgroup.com.apple.{name}",
        f"containers/Shared/SystemGroup/systemgroup.com.apple.{name}/Library",
        f"containers/Shared/SystemGroup/systemgroup.com.apple.{name}/Library/Caches",
    )),
)


def is_sha256(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def check_userland_report(report, data=None):
    """Require the declared userland profile to describe the supplied Data image."""
    require(isinstance(report, dict), "missing userland report")
    require(report.get("build") == "24A446", "wrong userland build")
    data_sha256 = report.get("data_sha256")
    require(is_sha256(data_sha256), "missing or invalid Data image digest")
    if data is not None:
        with Path(data).open("rb") as stream:
            measured = hashlib.file_digest(stream, "sha256").hexdigest()
        require(data_sha256 == measured, "userland report does not describe the supplied Data image")
    preferences = set(report.get("preferences", ()))
    require(set(USERLAND_PREFERENCES) <= preferences, "incomplete first-run preferences")
    wallpaper = report.get("wallpaper")
    require(isinstance(wallpaper, dict), "missing wallpaper report")
    require(wallpaper.get("source_sha256") == USERLAND_WALLPAPER_SHA256,
            "wrong wallpaper source")
    require(wallpaper.get("files") == 100 and wallpaper.get("unique") == 34,
            "incomplete D94AP wallpaper inventory")
    require(isinstance(wallpaper.get("bytes"), int) and wallpaper.get("bytes") > 0,
            "wallpaper payload is empty")
    system_groups = report.get("system_groups")
    require(isinstance(system_groups, dict), "missing system-group report")
    require(system_groups.get("root") == "/private/var/containers/Shared/SystemGroup",
            "wrong system-group root")
    require(tuple(system_groups.get("directories", ())) == USERLAND_SYSTEM_GROUPS,
            "incomplete Houji system-group parent")
    settings = report.get("settings")
    if settings is not None:
        require(isinstance(settings, dict), "invalid Settings payload report")
        require(settings.get("path") == USERLAND_SETTINGS_PATH,
                "Settings dylib is not in the writable Data root")
        require(is_sha256(settings.get("sha256")), "invalid Settings dylib digest")
        require(isinstance(settings.get("bytes"), int) and settings.get("bytes") > 0,
                "Settings dylib is empty")
        require(settings.get("loading_verified") is False,
                "userland build cannot claim kernel loader verification")
    return {
        "build": report["build"],
        "data_sha256": data_sha256,
        "preferences": sorted(preferences),
        "wallpaper": {
            "source_sha256": wallpaper["source_sha256"],
            "files": wallpaper["files"],
            "unique": wallpaper["unique"],
            "bytes": wallpaper["bytes"],
        },
        "settings": settings,
        "system_groups": {
            "root": system_groups["root"],
            "directories": list(USERLAND_SYSTEM_GROUPS),
        },
    }


def direct_window(spec, capacity):
    """Map only the active APFS container inside the larger reservation."""
    offset = capacity - data_window(spec, capacity)
    block = spec['lba_bytes']
    require(block == 4096 and spec['first_lba'] + offset // block == DIRECT_FIRST
            and offset + DIRECT_BYTES <= capacity, 'unexpected direct Data window')
    return dict(name=DATA, offset=offset, size=DIRECT_BYTES, reserved_bytes=capacity - offset,
                first_lba=DIRECT_FIRST, last_lba=DIRECT_FIRST + DIRECT_BYTES // block - 1,
                volume_uuid=DIRECT_VOLUME, container_uuid=DIRECT_CONTAINER,
                manifested=False, writable=True, included_in_image=False)


def check_direct_header(page):
    require(len(page) == 4096 and struct.unpack_from('<4sIQ', page, 32) ==
            (b'NXSB', 4096, DIRECT_BYTES // 4096), 'wrong direct APFS geometry')
    require(page[72:88] == uuid.UUID(DIRECT_CONTAINER).bytes, 'wrong direct APFS container')
    role = runpy.run_path(str(DEVICE / 'scripts/nx769j-storage-data-role.py'))
    require(struct.unpack_from('<Q', page)[0] == role['checksum'](page), 'invalid NXSB checksum')


def inspect_direct_image(stream):
    """Check the single-volume seed, including every resident APFS volume superblock."""
    role = runpy.run_path(str(DEVICE / 'scripts/nx769j-storage-data-role.py'))
    digest = hashlib.sha256()
    copies = {}
    offset = 0
    while chunk := stream.read(4 * MIB):
        if not offset:
            check_direct_header(chunk[:4096])
        digest.update(chunk)
        pos = chunk.find(b'APSB')
        while pos >= 0:
            if pos % 4096 == 32 and struct.unpack_from('<I', chunk, pos - 8)[0] == 13:
                page = chunk[pos-32:pos-32+4096]
                require(len(page) == 4096 and page[240:256] == uuid.UUID(DIRECT_VOLUME).bytes,
                        'unexpected APFS volume UUID')
                copies[(offset + pos - 32) // 4096] = (0, page)
            pos = chunk.find(b'APSB', pos + 4)
        offset += len(chunk)
    require(offset == DIRECT_BYTES, 'wrong raw Data image size')
    blocks = role['volume_copies'](copies, DIRECT_VOLUME)
    require(struct.unpack_from('<H', blocks[0][1], role['ROLE_OFFSET'])[0] == role['ROLE_DATA'],
            'missing APFS Data role')
    return digest.hexdigest()


def check_direct_staging(data, report):
    require(data.is_file() and data.stat().st_size == DIRECT_BYTES, 'expected a raw 4 GiB Data image')
    checked = check_userland_report(report)
    require(report.get('base_sha256') == DIRECT_SEED and report.get('uuid') == DIRECT_VOLUME
            and report.get('apfs_role') == 'Data' and report.get('format') == 'raw'
            and report.get('bytes') == DIRECT_BYTES, 'wrong direct Data seed or volume')
    with data.open('rb') as stream:
        require(inspect_direct_image(stream) == checked['data_sha256'], 'wrong staged Data digest')
    return checked


def geometry(device=DEVICE):
    spec = tomllib.loads((device / 'board.toml').read_text(encoding='utf-8'))['userdata']
    require([w['name'] for w in spec['windows']] == [*NAMES, DATA], 'unexpected windows')
    require((spec['first_lba'], spec['last_lba'], spec['lba_bytes']) == (115613440, 124002047, 4096),
            'review the measured unixnu extent')
    capacity = (spec['last_lba'] - spec['first_lba'] + 1) * spec['lba_bytes']
    require(data_window(spec, capacity) >= DATA_MINIMUM, 'the Data window is below 8 GiB')
    return capacity


def data_window(spec, capacity):
    """Bytes reserved at the end of unixnu for the writable Data volume."""
    size = spec.get('data_bytes', 0)
    if not size:
        return 0
    require(size % MIB == 0, 'the Data window is not MiB aligned')
    require(size <= capacity // 2, 'the Data window takes more than half the partition')
    require((capacity - size) % (1 << 30) == 0,
            'the Data window must leave a 1 GiB-aligned manifest region')
    return int(size)


def layout(volumes, capacity, data_bytes=0):
    """Lay out the manifested windows and return the manifest total.

    The returned total is where the manifest ends: it excludes the trailing Data
    window, which the root manifest never describes.
    """
    cursor, rows = MIB, []
    for name in (*NAMES, *(n + '.vroot' for n in NAMES)):
        volume = volumes[name.split('.')[0]]
        size = volume['image_bytes']
        require(size > 0 and size % 4096 == 0, 'unaligned root window')
        obj = name.endswith('.vroot')
        if obj:
            size = size // 4096 * 32
        digest = volume['hash_table_sha256' if obj else 'image_sha256']
        require(len(bytes.fromhex(digest)) == 32, 'bad digest')
        rows.append(dict(name=name, offset=cursor, size=size, sha256=digest))
        cursor += (size + MIB - 1) // MIB * MIB
    require(cursor <= capacity - data_bytes, 'the OS windows do not leave the Data window')
    return cursor, rows


def manifest(total, rows):
    data = bytearray(4096)
    struct.pack_into('<8sIIQ', data, 0, b'SHNGROOT', 2, len(rows), total)
    for i, row in enumerate(rows):
        obj = row['name'].endswith('.vroot')
        struct.pack_into('<32sQQII32s', data, 24 + i * 128, row['name'].encode('ascii'),
                         row['offset'], row['size'], 4096 if obj else 512, 3 if obj else 1,
                         bytes.fromhex(row['sha256']))
    data[-32:] = hashlib.sha256(data[:-32]).digest()
    return data


def fresh_read(stream):
    """Request a new read of this regular file on Linux, leaving other files alone."""
    if sys.platform == 'linux':
        os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


def stream_root(header, inputs, rows, total, output=None):
    """Hash the exact manifest stream, including zero padding, with optional materialization."""
    whole = hashlib.sha256()
    def emit(block):
        whole.update(block)
        if output is not None:
            require(output.write(block) == len(block), 'short root image write')
    emit(header)
    cursor = len(header)
    for row in rows:
        gap = row['offset'] - cursor
        require(0 <= gap < MIB, 'invalid root window offset')
        emit(bytes(gap))
        digest = hashlib.sha256()
        size = 0
        with inputs[row['name']].open('rb') as source:
            fresh_read(source)
            while block := source.read(4 * MIB):
                digest.update(block)
                size += len(block)
                emit(block)
        require(size == row['size'] and digest.hexdigest() == row['sha256'],
                'root source changed: ' + row['name'])
        cursor = row['offset'] + size
    require(0 <= total - cursor < MIB, 'invalid root trailer')
    emit(bytes(total - cursor))
    return whole.hexdigest()


def verify_image(path, total, rows, image_bytes=0):
    require(path.stat().st_size == (image_bytes or total), 'wrong image size')
    whole = hashlib.sha256()
    with path.open('rb') as f:
        header = f.read(4096)
        require(header == manifest(total, rows), 'bad root manifest')
        whole.update(header)
        for row in rows + [dict(offset=total, size=0, name='end')]:
            gap = row['offset'] - f.tell()
            require(0 <= gap < MIB and f.read(gap) == bytes(gap), 'nonzero or invalid padding')
            whole.update(bytes(gap))
            remaining, digest = row['size'], hashlib.sha256()
            while remaining:
                data = f.read(min(remaining, 4 * MIB))
                require(data, 'short image read')
                whole.update(data)
                digest.update(data)
                remaining -= len(data)
            if row['size']:
                require(digest.hexdigest() == row['sha256'], 'digest mismatch for ' + row['name'])
        # A Data window leaves the file longer than the manifest; the padding
        # between them must be zero and is checked by verify_data().
        require(f.tell() == total, 'manifest region mismatch')
        require(image_bytes or not f.read(1), 'trailing bytes')
    return whole.hexdigest()


def verify_data(path, total, data_offset, data_bytes, digest=None):
    """Check the padding and the writable window that follow the manifest."""
    require(data_bytes and data_offset == path.stat().st_size - data_bytes, 'Data window is not the tail')
    require(data_offset >= total, 'the Data window overlaps the manifest')
    with path.open('rb') as f:
        f.seek(total)
        gap = data_offset - total
        while gap:
            chunk = f.read(min(gap, 4 << 20))
            require(chunk, 'short read before the Data window')
            require(not any(chunk), 'nonzero padding before the Data window')
            gap -= len(chunk)
        remaining, seen = data_bytes, hashlib.sha256()
        while remaining:
            chunk = f.read(min(remaining, 4 << 20))
            require(chunk, 'short read inside the Data window')
            seen.update(chunk)
            remaining -= len(chunk)
    if digest is not None:
        require(seen.hexdigest() == digest, 'Data window digest mismatch')
    return seen.hexdigest()


def sign(name, raw, pins, cache, kit, library, work, policies):
    signer = runpy.run_path(str(kit / 'tools/manifest.py'))
    identity = pins[name.lower() + '_volume_uuid']
    expected = pins[name.lower() + '_image_sha256']
    require(raw.is_file() and raw.stat().st_size % 4096 == 0, 'expected a raw APFS disk')
    with raw.open('rb') as f:
        fresh_read(f)
        require(hashlib.file_digest(f, 'sha256').hexdigest() == expected, name + ' does not match the profile')
        f.seek(0)
        fresh_read(f)
        record = signer['make'](f, raw.stat().st_size, cache / 'owner.pem', cache / 'owner-public.pem',
                                uuid.UUID(identity), 1, work)
    require(record['image_sha256'] == expected, name + ' changed while signing')
    anchor = work / 'trusted-key.bin'
    key = policies / 'trusted-key.bin'
    if key.exists():
        require(key.read_bytes() == anchor.read_bytes(), 'owner key changed')
    else:
        shutil.copyfile(anchor, key)
    report = policies / (name + '.verification.json')
    with raw.open('rb') as source:
        fresh_read(source)
    subprocess.run([sys.executable, str(kit / 'tools/verify_image.py'), '--library', str(library),
                    '--manifest', str(work / 'manifest.bin'), '--trusted-key', str(key), '--image', str(raw),
                    '--volume-uuid', identity, '--minimum-generation', '1', '--output', str(report)], check=True)
    verified = json.loads(report.read_text())
    require(verified['real_c_signature_and_block_verification'] and verified['image_sha256'] == expected
            and verified['volume_uuid'] == identity and verified['blocks_verified'] == record['block_count']
            and verified['trusted_key_sha256'] == record['trusted_key_sha256'], 'verification mismatch')
    with (work / 'manifest.bin').open('rb') as f:
        (policies / (name + '.policy.bin')).write_bytes(f.read(HEADER))
    return record


def build(args):
    pins = tomllib.loads((DEVICE / 'os-profiles' / PROFILE / 'profile.toml').read_text(encoding='utf-8'))['root']
    cache = DEVICE / '.cache/verified-root'
    policies = cache / 'policies' / PROFILE
    target = args.output.resolve()
    require(not policies.exists() and not target.exists(), 'preserve existing policies and output')
    spec = tomllib.loads((DEVICE / 'board.toml').read_text(encoding='utf-8'))['userdata']
    capacity = geometry()
    data = direct_window(spec, capacity)
    require((spec.get('hfs_first_lba'), spec.get('hfs_blocks'), spec.get('hfs_grown_blocks')) ==
            (119807744, 786432, 4194304), 'unexpected Resident HFSX reservation')
    limit = (spec['hfs_first_lba'] - spec['first_lba']) * spec['lba_bytes']
    require(limit == 16 << 30 and limit + (3 << 30) < data['offset'] and
            limit + spec['hfs_grown_blocks'] * spec['lba_bytes'] == capacity,
            'invalid HFSX or historical APFS boundary')
    require(bool(args.data) == bool(args.userland_report), 'provide --data and --userland-report together')
    if args.data:
        data['staging'] = check_direct_staging(
            args.data, json.loads(args.userland_report.read_text(encoding='utf-8')))
    inputs = {'OS': args.os, 'SystemOS': args.systemos}
    target.parent.mkdir(parents=True, exist_ok=True)
    if args.new_owner:
        # A new trust anchor belongs only to a new test installation.
        cache.mkdir(mode=0o700, parents=True, exist_ok=False)
        runpy.run_path(str(DEVICE / 'scripts/make-root-policies.py'))['owner_key'](cache)
    require(all((cache / name).is_file() for name in ('owner.pem', 'owner-public.pem')),
            'provide the matching owner key pair or use --new-owner in an isolated fresh checkout')
    policies.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp, tempfile.TemporaryDirectory(dir=policies.parent) as staging:
        work, bundle = Path(tmp), Path(staging)
        result = work / 'root'
        result.mkdir()
        volumes = {}
        for name in NAMES:
            volumes[name] = sign(name, inputs[name], pins, cache, args.kit, args.library, work / name, bundle)
            obj = name + '.vroot'
            inputs[obj] = result / obj
            (work / name / 'hashes.bin').rename(inputs[obj])
        total, rows = layout(volumes, capacity, capacity - limit + ROOT_GUARD)
        image = result / 'unixnu.img'
        header = manifest(total, rows)
        if args.policies_only:
            (result / 'manifest.bin').write_bytes(header)
            digest = stream_root(header, inputs, rows, total)
        else:
            with image.open('xb') as out:
                digest = stream_root(header, inputs, rows, total, out)
            require(verify_image(image, total, rows) == digest, 'root readback differs from input stream')
        report = dict(profile=PROFILE, target_partition='unixnu', partition_bytes=capacity,
                      image_bytes=total, manifest_bytes=total, data=data,
                      image_written=not args.policies_only,
                      image_sha256=digest, manifest_sha256=hashlib.sha256(header).hexdigest(),
                      windows=rows[:2], objects=rows[2:], volumes=volumes, hardware_tested=False)
        (result / 'unixnu.json').write_text(json.dumps(report, indent=2) + '\n')
        (bundle / 'unixnu.json').write_bytes((result / 'unixnu.json').read_bytes())
        result.rename(target)
        Path(staging).rename(policies)
        mode = 'verified stream only' if args.policies_only else 'image and readback'
        print(f'PASS unixnu ({mode}) {total} bytes SHA-256 {digest}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('os', 'systemos', 'kit', 'library', 'output'):
        parser.add_argument('--' + option, required=True, type=Path)
    parser.add_argument('--data', type=Path, help='validate a separate 4 GiB raw Data staging copy only')
    parser.add_argument('--userland-report', type=Path,
                        help='JSON emitted with the Data container wallpaper/preferences checks')
    parser.add_argument('--new-owner', action='store_true',
                        help='Create an isolated test owner only if the entire verified-root directory is absent')
    parser.add_argument('--policies-only', action='store_true',
                        help='Verify all input bytes and emit signed policies, block tables and manifest without writing unixnu.img')
    build(parser.parse_args())
