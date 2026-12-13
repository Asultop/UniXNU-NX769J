#!/usr/bin/env python3
"""Build and verify the 24A446 read-only unixnu image on the host. No device access."""
import argparse
import hashlib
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
MIB = 1 << 20
HEADER = 544


def require(ok, why):
    if not ok:
        raise ValueError(why)


def geometry(device=DEVICE):
    spec = tomllib.loads((device / 'board.toml').read_text(encoding='utf-8'))['userdata']
    require([w['name'] for w in spec['windows']] == list(NAMES), 'unexpected windows')
    require((spec['first_lba'], spec['last_lba'], spec['lba_bytes']) == (115613440, 124002047, 4096),
            'review the measured unixnu extent')
    return (spec['last_lba'] - spec['first_lba'] + 1) * spec['lba_bytes']


def layout(volumes, capacity):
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
    require(cursor <= capacity, 'image exceeds unixnu')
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


def verify_image(path, total, rows):
    require(path.stat().st_size == total, 'wrong image size')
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
        require(not f.read(1), 'trailing bytes')
    return whole.hexdigest()


def sign(name, raw, pins, cache, kit, library, work, policies):
    signer = runpy.run_path(str(kit / 'tools/manifest.py'))
    identity = pins[name.lower() + '_volume_uuid']
    expected = pins[name.lower() + '_image_sha256']
    require(raw.is_file() and raw.stat().st_size % 4096 == 0, 'expected a raw APFS disk')
    with raw.open('rb') as f:
        require(hashlib.file_digest(f, 'sha256').hexdigest() == expected, name + ' does not match the profile')
        f.seek(0)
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
    capacity = geometry()
    inputs = {'OS': args.os, 'SystemOS': args.systemos}
    target.parent.mkdir(parents=True, exist_ok=True)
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
        total, rows = layout(volumes, capacity)
        image = result / 'unixnu.img'
        header = manifest(total, rows)
        with image.open('xb') as out:
            out.write(header)
            for row in rows:
                out.seek(row['offset'])
                with inputs[row['name']].open('rb') as source:
                    shutil.copyfileobj(source, out, 4 * MIB)
                require(out.tell() == row['offset'] + row['size'], 'input size changed')
            out.truncate(total)
        digest = verify_image(image, total, rows)
        report = dict(profile=PROFILE, target_partition='unixnu', partition_bytes=capacity, image_bytes=total,
                      image_sha256=digest, manifest_sha256=hashlib.sha256(header).hexdigest(),
                      windows=rows[:2], objects=rows[2:], volumes=volumes, hardware_tested=False)
        (result / 'unixnu.json').write_text(json.dumps(report, indent=2) + '\n')
        (bundle / 'unixnu.json').write_bytes((result / 'unixnu.json').read_bytes())
        result.rename(target)
        Path(staging).rename(policies)
        print(f'PASS unixnu {total} bytes SHA-256 {digest}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('os', 'systemos', 'kit', 'library', 'output'):
        parser.add_argument('--' + option, required=True, type=Path)
    build(parser.parse_args())
