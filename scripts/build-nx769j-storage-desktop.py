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
import tempfile

attach = runpy.run_path(str(Path(__file__).with_name('build-owned-data-seed.py')))['attach']
BUILD = '24A446'
VOLUME = '8B08A137-2902-40D5-8DC1-44B8F570ABB8'
# Only the clean, unprovisioned test seed used in runs 1-17.
BASE_SHA256 = '0e9d8ef06ca5051bdaf4082608ba2119bc012d0fdefa577dad6ee55bd20f6f56'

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


def preferences(mount, volume, *, write):
    if (volume['VolumeName'] != 'OwnerData' or volume['VolumeUUID'] != VOLUME or
            volume.get('APFSVolumeRoles') or volume['Writable'] != write):
        raise ValueError('Expected the roleless D94AP RAM test volume')
    parent = mount
    for part in ('mobile', 'Library', 'Preferences'):
        parent = parent / part
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or (info.st_uid, info.st_gid) != (501, 501):
            raise ValueError(f'Expected an iOS mobile directory at {parent}')
    for domain, values in PROFILE.items():
        path = parent / (domain + '.plist')
        if write:
            with path.open('xb') as f:
                plistlib.dump(values, f, fmt=plistlib.FMT_BINARY)
                os.fchmod(f.fileno(), 0o600)
                os.fchown(f.fileno(), 501, 501)
        info = path.lstat()
        if (info.st_mode != stat.S_IFREG | 0o600 or (info.st_uid, info.st_gid) != (501, 501) or
                path.read_bytes() != plistlib.dumps(values, fmt=plistlib.FMT_BINARY)):
            raise ValueError(f'Incorrect preference bytes or ownership at {path}')


def build(unixnu, source, output):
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
        disk, mount, result = work / 'test.raw', work / 'mnt', work / 'test.dbr'
        mount.mkdir()
        with disk.open('xb') as f:
            f.truncate(size)
            for offset, data in extents:
                f.seek(offset)
                f.write(data)
        for readonly in (False, True):
            with attach(disk, mount, raw=True, readonly=readonly) as volume:
                preferences(mount, volume, write=not readonly)
        metadata = packer['pack'](disk, result)
        os.link(result, output)
    return dict(metadata, build=BUILD, uuid=VOLUME, base_sha256=BASE_SHA256, preferences=list(PROFILE))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--unixnu', required=True, type=Path)
    cli.add_argument('--source', required=True, type=Path, help='original packed 24A446 test seed')
    cli.add_argument('--output', required=True, type=Path, help='new DBRDISK1 image')
    args = cli.parse_args()
    if getattr(os, 'geteuid', lambda: None)() != 0:
        cli.error('Run on the build Mac as root to retain iOS ownership')
    print(json.dumps(build(args.unixnu, args.source, args.output), indent=2))
