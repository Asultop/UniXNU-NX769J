#!/usr/bin/env python3
"""Restore 20F66 file ownership in a packed APFS Data seed after host-side edits."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import plistlib
import runpy
import stat
import subprocess
import tempfile


@contextmanager
def attach(image, mount, *, raw=False, readonly=True):
    args = ['hdiutil', 'attach', '-nobrowse', '-owners', 'on', '-plist', '-mountpoint', str(mount)]
    if readonly:
        args.append('-readonly')
    if raw:
        args.extend(['-imagekey', 'diskimage-class=CRawDiskImage'])
    entities = plistlib.loads(subprocess.check_output([*args, str(image)]))['system-entities']
    try:
        info = plistlib.loads(subprocess.check_output(['diskutil', 'info', '-plist', str(mount)]))
        if (info['MountPoint'] != str(mount) or not info['GlobalPermissionsEnabled'] or
                info['Writable'] == readonly or info['FilesystemType'] != 'apfs'):
            raise ValueError(f'Unexpected APFS mount settings at {mount}')
        yield info
    finally:
        subprocess.run(['hdiutil', 'detach', '-quiet', entities[0]['dev-entry']], check=True)


def restore(source, target, owner):
    """Restore matching entries. New entries inherit their iOS parent UID and GID."""
    dest = target.lstat()
    matched = os.path.lexists(source)
    mode = dest.st_mode
    if matched:
        original = source.lstat()
        if stat.S_IFMT(original.st_mode) != stat.S_IFMT(mode):
            raise ValueError(f'File type differs from iOS at {source}')
        owner = original.st_uid, original.st_gid
        mode = original.st_mode
    os.chown(target, *owner, follow_symlinks=False)
    if not stat.S_ISLNK(mode):
        os.chmod(target, stat.S_IMODE(mode))
    if stat.S_ISDIR(mode):
        for child in target.iterdir():
            restore(source / child.name, child, owner)


def build(args):
    packer = runpy.run_path(str(args.unixnu / 'drivers/DarwinBoot/Test/packed_ramdisk.py'))
    if args.source.stat().st_size > packer['MAX_INPUT']:
        raise ValueError('Packed seed exceeds the DarwinBoot input limit')
    blob = args.source.read_bytes()
    size, extents = packer['regions'](blob)
    if args.output.exists():
        raise FileExistsError(args.output)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        work = Path(tmp).resolve()
        raw, system, data = work / 'seed.raw', work / 'os', work / 'data'
        system.mkdir()
        data.mkdir()
        with raw.open('xb') as stream:
            stream.truncate(size)
            for offset, content in extents:
                stream.seek(offset)
                stream.write(content)
        with attach(args.os_image.resolve(), system), attach(raw, data, raw=True, readonly=False) as volume:
            version = plistlib.loads((system / 'System/Library/CoreServices/SystemVersion.plist').read_bytes())
            if version['ProductBuildVersion'] != '20F66' or volume['VolumeName'] != 'OwnerData':
                raise ValueError('Expected the 20F66 OS image and an OwnerData seed')
            var = system / 'private/var'
            if var.resolve() != var or not var.is_dir() or (data / 'mobile').is_symlink() or not (data / 'mobile').is_dir():
                raise ValueError('Invalid OS or Data root')
            root = var.stat()
            os.chown(data, root.st_uid, root.st_gid)
            os.chmod(data, stat.S_IMODE(root.st_mode))
            for child in data.iterdir():
                if child.name.startswith('.') and not os.path.lexists(var / child.name):
                    continue  # APFS and macOS maintain private entries at the volume root.
                restore(var / child.name, child, (root.st_uid, root.st_gid))
        packed = work / 'owned.dbr'
        metadata = packer['pack'](raw, packed)
        os.link(packed, args.output)
    return {'volume_uuid': volume['VolumeUUID'], 'source_sha256': hashlib.sha256(blob).hexdigest(),
            'encoded_sha256': metadata['encoded_sha256'], 'seed_identity': metadata['sha256'],
            'size': size, 'encoded_bytes': metadata['encoded_bytes']}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--unixnu', required=True, type=Path, help='UniXNU checkout with DarwinBoot')
    parser.add_argument('--os-image', required=True, type=Path, help='20F66 OS disk image')
    parser.add_argument('--source', required=True, type=Path, help='packed Data seed after preference edits')
    parser.add_argument('--output', required=True, type=Path, help='new packed seed in an existing directory')
    args = parser.parse_args()
    if getattr(os, 'geteuid', lambda: None)() != 0:
        parser.error('Run as root on macOS to restore numeric file ownership')
    print(json.dumps(build(args), indent=2))
