#!/usr/bin/env python3
"""Build a v4 A-slot normal boot image from the installed Tango and board firmware."""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

from pyfatfs.PyFatFS import PyFatFS
import fdt

ROOT = Path(__file__).resolve().parents[1]
REC = runpy.run_path(str(ROOT / 'scripts/build-recovery-menu-image.py'))
PINS = dict(runpy.run_path(str(ROOT / 'scripts/build-ram-probe-payload.py'))['KERNEL_CDC'],
            **{'kernel.macho': '8b905a47846bcbbd562d6fe3b4129b09c8524b034f5c4176c02f3db971c0ff82'})
BASE, INFO, ENTRY, SHIM, FAT = 0xa8000000, 0x02800000, 0x02801000, 0x02820000, 0x02b21000
END = FAT + REC['FAT_SIZE']
GZIP_LOAD_OFFSET = 0x80000
ORIGINAL = '5934e1c72fdf76a24cf6ebf85ba3bdfde0584e8bbd27c0e02b0eb7a4170d5110'
SIGNATURE = 0x315257504a36374e
require = REC['require']


def checked_fat(source, dest, kernel_sha256):
    shutil.copyfile(source, dest)
    require(dest.stat().st_size == REC['FAT_SIZE'], 'Unexpected FAT size')
    with PyFatFS(str(dest)) as volume:
        menu = '/EFI/UniXNU/unixnu.toml'
        require(volume.readbytes(menu) == REC['MENU'].read_bytes(), 'Expected the verified recovery FAT')
        volume.writebytes(menu, (ROOT / 'firmware/menu/power-on.toml').read_bytes())
    with PyFatFS(str(dest), read_only=True) as volume:
        require(volume.readbytes(menu) == (ROOT / 'firmware/menu/power-on.toml').read_bytes(), 'FAT menu readback')
        for name, pin in {**PINS, 'kernel.macho': kernel_sha256}.items():
            data = volume.readbytes('/EFI/UniXNU/Payloads/' + name)
            require(hashlib.sha256(data).hexdigest() == pin, name)
            if name == 'kernel.macho':
                require(b'no unixnu partition' in data and b'no userdata partition' not in data,
                        'Expected the dedicated unixnu GPT root driver')
    return dest.read_bytes()


def verify_layout(abl, phys):
    props = dict(fdt.walk(abl))['/chosen']
    start, end = [int.from_bytes(props['linux,initrd-' + key], 'big') for key in ('start', 'end')]
    require(len(abl) == int.from_bytes(abl[4:8], 'big') and 40 <= len(abl) <= 2 << 20, 'Invalid ABL FDT length')
    bundle_end = BASE + GZIP_LOAD_OFFSET + END
    require(bundle_end <= phys and phys % 8 == 0 and phys + len(abl) <= start < end <= 0xb8000000,
            'Bundle exceeds the observed ABL load bounds')
    # Check the FDT header's reservation map as well as /reserved-memory nodes.
    rsv = struct.unpack_from('>I', abl, 16)[0]
    require(rsv >= 40 and rsv % 8 == 0, 'Invalid FDT reservation table')
    while rsv + 16 <= len(abl):
        addr, length = struct.unpack_from('>QQ', abl, rsv)
        rsv += 16
        if (addr, length) == (0, 0):
            break
        require(length == 0 or addr >= bundle_end or addr + length <= 0xa7100000,
                'ABL FDT reservation table collision')
    else:
        raise ValueError('Unterminated FDT reservation table')
    for reg in fdt.reservations(abl):
        require(not reg.fixed or reg.address >= bundle_end or reg.address + reg.size <= 0xa7100000,
                'ABL reserved-memory collision: ' + reg.name)


def build(args, work):
    stock = args.boot.read_bytes()
    require(hashlib.sha256(stock).hexdigest() == ORIGINAL, 'Expected the installed 96 MiB Tango boot backup')
    hdr = bytearray(stock[:4096])
    klen, rlen, _, hsize = struct.unpack_from('<4I', hdr, 8)
    require(hdr[:8] == b'ANDROID!' and hsize == 1584 and rlen == 0 and int.from_bytes(hdr[40:44], 'little') == 4
            and not any(hdr[1580:1584]), 'Unexpected boot v4 geometry')
    kernel = stock[4096:4096 + klen]
    offset, runtime = struct.unpack_from('<QQ', kernel, 8)
    require(kernel[56:60] == b'ARM\x64' and offset == 0 and klen <= runtime <= INFO, 'Unexpected Tango layout')
    verify_layout(args.abl_fdt.read_bytes(), args.fdt_address)
    shim, dtb, fd = [p.read_bytes() for p in (args.shim, args.dtb, args.fd)]
    require(hashlib.sha256(shim).hexdigest() == REC['SHIM_SHA'] and hashlib.sha256(dtb).hexdigest() == REC['DTB_SHA'],
            'Wrong NX769J BootShim or transport DTB')
    extract = runpy.run_path(str(ROOT / 'scripts/extract-uefi-drivers.py'))
    names = {e['name'] for e in extract['flatten'](extract['collect'](fd))}
    require(len(fd) == 0x300000 and {'Nx769jPowerOnFatDxe', 'UniXNU', 'DarwinBoot'} <= names and
            not {'Nx769jRecoveryFatDxe', 'UniXNURamDiskDxe'} & names, 'Expected the normal-entry board FD')
    fat = checked_fat(args.fat, work / 'menu.fat', args.root_kernel_sha256)
    entry = args.entry.read_bytes()
    require(0 < len(entry) <= 0xf000 and SHIM + len(shim) + len(fd) <= FAT, 'Overlapping firmware input')
    bundle = bytearray(END)
    bundle[:klen] = kernel
    # Retain Tango in place. Only its first page header changes before SEC.
    struct.pack_into('<II', bundle, 0, 0x14000000 | (ENTRY // 4), 0)
    struct.pack_into('<Q', bundle, 16, END)
    struct.pack_into('<Q', bundle, 56, 0x644d5241)  # raw Image, no PE entry
    struct.pack_into('<QQ64s', bundle, INFO, SIGNATURE, klen, kernel[:64])
    bundle[ENTRY:ENTRY + len(entry)] = entry
    bundle[SHIM:SHIM+len(shim)+len(fd)] = shim + fd
    bundle[FAT:] = fat
    compressed = gzip.compress(bundle, mtime=0) + dtb
    struct.pack_into('<I', hdr, 8, len(compressed))
    image = work / 'boot.img'
    image.write_bytes(hdr + REC['padded'](compressed))
    avb = [sys.executable, str(args.avbtool)]
    subprocess.run(avb + ['add_hash_footer', '--image', str(image), '--partition_name', 'boot', '--partition_size',
                  str(len(stock)), '--algorithm', 'NONE', '--salt', ORIGINAL,
                  '--prop', 'com.android.build.boot.os_version:14', '--prop', 'com.android.build.boot.security_patch:2025-03-01',
                  '--prop', 'com.android.build.boot.fingerprint:nubia/NX769J/NX769J:14/UKQ1.230917.001/20250331.162825:user/release-keys'], check=True)
    subprocess.run(avb + ['verify_image', '--image', str(image)], check=True)
    with image.open('rb') as fp:
        require(fp.read(4096) == hdr and image.stat().st_size == len(stock), 'Boot geometry readback failed')
        stream = zlib.decompressobj(31)
        raw = stream.decompress(fp.read(len(compressed)))
    require(stream.eof and stream.unused_data == dtb and raw == bundle and
            raw[INFO+16:INFO+80] + raw[64:klen] == kernel, 'Kernel reconstruction or bundle readback failed')
    return image


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ('boot', 'entry', 'shim', 'dtb', 'abl-fdt', 'fd', 'fat', 'avbtool', 'out'):
        cli.add_argument('--' + key, type=Path, required=True)
    cli.add_argument('--root-kernel-sha256', default=PINS['kernel.macho'],
                     help='pin the linked kernel containing the owner-signed root policies')
    cli.add_argument('--fdt-address', type=lambda s: int(s, 0), required=True)
    args = cli.parse_args()
    with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        os.link(build(args, Path(tmp)), args.out)
    with args.out.open('rb') as fp:
        print(args.out, hashlib.file_digest(fp, 'sha256').hexdigest())
