#!/usr/bin/env python3
"""Package a dedicated v4 UEFI recovery menu. This is not TWRPNX769J.img."""

import argparse
import gzip
import hashlib
import os
import runpy
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from pyfatfs.PyFatFS import PyFatFS

ROOT = Path(__file__).resolve().parents[1]
MENU = ROOT / 'firmware/menu/recovery.toml'
PAGE = 4096
FAT_SIZE = 64 << 20
RECOVERY_SIZE = 100 << 20
MAGIC = b'NX769J-REC-FAT01'
TWRP_NAME = 'twrpnx769j.img'
SHIM_SHA = 'f7ee5e091c70ece86710bcc99256974a66b41134b5b07d77ceea2cfa9f758d16'
DTB_SHA = '5d4eb7dafc98571c68b336735b015f4e978e2b86b48cd8bc27f73af04eae5c0b'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def padded(data):
    return data + bytes(-len(data) % PAGE)


def check_output_name(path):
    if path.name.casefold() in {TWRP_NAME, 'recovery.img'}:
        raise ValueError('recovery-menu output is not TWRP; use NX769J-recovery-menu.img')


def build(args, work):
    shim = args.shim.read_bytes()
    dtb = args.dtb.read_bytes()
    require(hashlib.sha256(shim).hexdigest() == SHIM_SHA, 'Unexpected NX769J BootShim')
    require(hashlib.sha256(dtb).hexdigest() == DTB_SHA, 'Unexpected transport DTB')
    fd = args.fd.read_bytes()
    extract = runpy.run_path(str(ROOT / 'scripts/extract-uefi-drivers.py'))
    names = {entry['name'] for entry in extract['flatten'](extract['collect'](fd))}
    require(len(fd) == 0x300000 and {'Nx769jRecoveryFatDxe', 'UniXNU', 'DarwinBoot'} <= names
            and 'UniXNURamDiskDxe' not in names, 'Rebuild the probe FD with NX769J_RECOVERY_MENU=1')
    raw = args.fat.read_bytes()
    require(len(raw) == FAT_SIZE, 'Expected a 64 MiB initrd')
    with PyFatFS(str(args.fat), read_only=True) as fs:
        require(fs.readbytes('/EFI/UniXNU/unixnu.toml') == MENU.read_bytes(), 'Wrong menu in recovery FAT')
        for member in ('kernel.macho', 'kernel.macho.adt', 'kernel.macho.trustcache'):
            require(fs.getsize('/EFI/UniXNU/Payloads/' + member) > 0, 'Missing payload ' + member)
    # ABL chooses the device DT and assembles the initrd. The DXE driver locates
    # this framed member even when a vendor ramdisk is prepended to it.
    kernel = gzip.compress(shim + fd, mtime=0) + dtb
    ramdisk = struct.pack('<16sQQ', MAGIC, FAT_SIZE, 0) + raw
    header = bytearray(PAGE)
    header[:8] = b'ANDROID!'
    struct.pack_into('<4I', header, 8, len(kernel), len(ramdisk), 0, 1584)
    struct.pack_into('<I', header, 40, 4)
    image = work / 'NX769J-recovery-menu.img'
    image.write_bytes(header + padded(kernel) + padded(ramdisk))
    avb = [sys.executable, str(args.avbtool)]
    subprocess.run(avb + ['add_hash_footer', '--image', str(image), '--partition_name', 'recovery',
                          '--partition_size', str(RECOVERY_SIZE), '--algorithm', 'NONE',
                          '--salt', hashlib.sha256(ramdisk).hexdigest()], check=True)
    subprocess.run(avb + ['verify_image', '--image', str(image)], check=True)
    with image.open('rb') as stream:
        require(stream.read(PAGE) == header and stream.read(len(kernel)) == kernel, 'Recovery kernel readback failed')
        stream.seek(PAGE + len(padded(kernel)))
        require(stream.read(len(ramdisk)) == ramdisk and image.stat().st_size == RECOVERY_SIZE,
                'Recovery ramdisk readback failed')
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('fd', 'shim', 'dtb', 'fat', 'avbtool', 'out'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    try:
        check_output_name(args.out)
    except ValueError as error:
        parser.error(str(error))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.out.exists():
        parser.error('--out must name a new host file')
    with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        image = build(args, Path(tmp))
        os.link(image, args.out)
    print(f'{args.out}: {args.out.stat().st_size} bytes (dedicated UEFI menu, not TWRP)')


if __name__ == '__main__':
    main()
