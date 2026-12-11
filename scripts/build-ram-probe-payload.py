#!/usr/bin/env python3
"""Build the handset FAT for the 20F66 entry hold or continuing kernel probe."""

import argparse
import hashlib
import runpy
import shutil
import tempfile
from pathlib import Path

from nx769j_edl_image import check_edl_text

ROOT = Path(__file__).resolve().parents[1]
MENUS = ROOT / 'firmware/menu'
ENTRY_HOLD = {
    'kernel.macho': '978fef3b1048daee5e826ac0e659b6f0d991a77179dab42846a334c8a4c7af0f',
    'kernel.macho.adt': '25e36298cb252903776a66cd067c23e5ae710989b119619d4b495ce4760404af',
    'kernel.macho.trustcache': 'd29198a360894248df37b1aab9c470596903048c7333c732e7d7a7f251dbbd5c',
}
KERNEL_PROGRESS = {
    **ENTRY_HOLD,
    'kernel.macho': '526088069fb64c81d51d09cf0e254bb7b6362becdb99fb263ac32676a07b6c4c',
    'kernel.macho.adt': '96e0f5ff0fe28f6492d39d819c88b112cdea5162ec1855bd219c9c057b56cd67',
}
KERNEL_CDC = {**KERNEL_PROGRESS, 'kernel.macho': '95c8ad9293b96c0f287616adf3ed0bf8c301dae7b8e052d7fb35a53e1774ed8c'}
MODES = {
    'entry-hold': (ENTRY_HOLD, 'ram-probe.toml'),
    'kernel-progress': (KERNEL_PROGRESS, 'ram-progress.toml'),
    'kernel-cdc': (KERNEL_CDC, 'ram-cdc.toml'),
    'recovery-menu': (KERNEL_CDC, 'recovery.toml'),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--payloads', type=Path, required=True, help='Directory with the three files for the selected probe')
    parser.add_argument('--mode', choices=MODES, default='entry-hold')
    parser.add_argument('--out', type=Path, required=True, help='New output directory')
    parser.add_argument('--qemu-fd', type=Path, help='Also build a host ESP using EFI binaries from this board FD')
    parser.add_argument('--seven-zip', default='7z')
    parser.add_argument('--cdc-kernel-sha256', metavar='SHA256',
                        help='pin a newly built kernel for the CDC or recovery menu')
    args = parser.parse_args()
    if args.cdc_kernel_sha256 is not None:
        digest = args.cdc_kernel_sha256.lower()
        if args.mode not in ('kernel-cdc', 'recovery-menu') or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            parser.error('--cdc-kernel-sha256 requires kernel-cdc or recovery-menu mode and a 64-digit hexadecimal digest')
    lab = runpy.run_path(str(ROOT / 'scripts/verify-menu64-payload.py'))
    args.out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=args.out) as tmp:
        work = Path(tmp)
        stage = work / 'stage'
        package = stage / 'EFI/UniXNU'
        payloads = package / 'Payloads'
        payloads.mkdir(parents=True)
        pins, menu = MODES[args.mode]
        if args.cdc_kernel_sha256 is not None:
            pins = {**pins, 'kernel.macho': digest}
        for name, expected in pins.items():
            source = args.payloads / name
            content = source.read_bytes()
            if hashlib.sha256(content).hexdigest() != expected:
                raise ValueError(f'Unexpected probe input: {source}')
            if args.mode in ('kernel-cdc', 'recovery-menu') and name == 'kernel.macho' and b'NX769J EDL READY ' in content:
                check_edl_text(content)
            (payloads / name).write_bytes(content)
        shutil.copyfile(MENUS / menu, package / 'unixnu.toml')
        image = work / 'initrd.fat'
        lab['write_volume'](stage, image)
        if args.qemu_fd:
            args.fd = args.qemu_fd
            lab['add_qemu_drivers'](stage, args)
            esp = work / 'qemu-esp.img'
            lab['write_volume'](stage, esp)
            esp.replace(args.out / esp.name)
        image.replace(args.out / image.name)


if __name__ == '__main__':
    main()
