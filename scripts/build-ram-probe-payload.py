#!/usr/bin/env python3
"""Build the handset FAT from the halted 20F66 probe. The FD supplies both EFI programs."""

import argparse
import hashlib
import runpy
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MENU = ROOT / 'firmware/menu/ram-probe.toml'
PAYLOADS = {
    'kernel.macho': '978fef3b1048daee5e826ac0e659b6f0d991a77179dab42846a334c8a4c7af0f',
    'kernel.macho.adt': '25e36298cb252903776a66cd067c23e5ae710989b119619d4b495ce4760404af',
    'kernel.macho.trustcache': 'd29198a360894248df37b1aab9c470596903048c7333c732e7d7a7f251dbbd5c',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--payloads', type=Path, required=True, help='Directory with the three entry-probe files')
    parser.add_argument('--out', type=Path, required=True, help='New output directory')
    parser.add_argument('--qemu-fd', type=Path, help='Also build a host ESP using EFI binaries from this board FD')
    parser.add_argument('--seven-zip', default='7z')
    args = parser.parse_args()
    lab = runpy.run_path(str(ROOT / 'scripts/verify-menu64-payload.py'))
    args.out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=args.out) as tmp:
        work = Path(tmp)
        stage = work / 'stage'
        package = stage / 'EFI/UniXNU'
        payloads = package / 'Payloads'
        payloads.mkdir(parents=True)
        for name, expected in PAYLOADS.items():
            content = (args.payloads / name).read_bytes()
            if hashlib.sha256(content).hexdigest() != expected:
                raise ValueError(f'Unexpected entry-probe input: {name}')
            (payloads / name).write_bytes(content)
        shutil.copyfile(MENU, package / 'unixnu.toml')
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
