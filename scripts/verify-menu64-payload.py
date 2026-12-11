#!/usr/bin/env python3
"""Repack the known 20F66 inputs and exercise the one-shot menu on Windows QEMU."""

import argparse
import hashlib
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from pyfatfs.PyFat import PyFat
from pyfatfs.PyFatFS import PyFatFS

ROOT = Path(__file__).resolve().parents[1]
INPUT_SHA256 = '64eb99eae72bd8c70f4e0f6780021a2032a4dde1704a7e9ce025157ddb61f1cc'
SIZE = 64 * 1024 * 1024
MENU = ROOT / 'docs/superpowers/specs/nx769j-one-shot-menu.toml'


def write_volume(stage, image):
    image.touch()
    fat = PyFat()
    fat.mkfs(str(image), PyFat.FAT_TYPE_FAT16, size=SIZE, label='NX769JESP', volume_id=0x53484E47)
    fat.close()
    with PyFatFS(str(image)) as volume:
        for path in sorted(stage.rglob('*')):
            name = path.relative_to(stage).as_posix()
            if path.is_dir():
                volume.makedir(name)
            else:
                volume.writebytes(name, path.read_bytes())
    with PyFatFS(str(image), read_only=True) as volume:
        for path in stage.rglob('*'):
            if path.is_file() and volume.readbytes(path.relative_to(stage).as_posix()) != path.read_bytes():
                raise ValueError(f'FAT readback mismatch: {path.name}')
    if image.stat().st_size != SIZE:
        raise ValueError(f'Unexpected FAT size: {image.stat().st_size}')


def add_qemu_drivers(stage, args):
    (stage / 'EFI/BOOT').mkdir()
    for source, dest in [('UniXNU.efi', 'EFI/BOOT/BOOTAA64.EFI'),
                         ('DarwinBoot.efi', 'EFI/UniXNU/Payloads/DarwinBoot.efi')]:
        member = '9E21FD93\\EE4E5898\\VOLUME\\' + source
        efi = subprocess.check_output([args.seven_zip, 'x', '-so', '-tUEFIf', args.fd, member])
        if not efi.startswith(b'MZ'):
            raise ValueError(f'Missing firmware member {member}')
        (stage / dest).write_bytes(efi)
    with (stage / 'EFI/UniXNU/unixnu.toml').open('ab') as config:
        config.write(b'\n[[driver]]\npath = "Payloads/DarwinBoot.efi"\n')


def vm_command(image, qemu, variables):
    shutil.copyfile(qemu / 'share/edk2-arm-vars.fd', variables)
    return [qemu / 'qemu-system-aarch64.exe', '-M', 'virt', '-accel', 'tcg', '-cpu', 'cortex-a72',
            '-m', '4G', '-smp', '2', '-drive', f'if=pflash,format=raw,readonly=on,file={qemu}/share/edk2-aarch64-code.fd',
            '-drive', f'if=pflash,format=raw,file={variables}', '-drive', f'if=none,id=esp,format=raw,readonly=on,file={image}',
            '-device', 'virtio-blk-pci,drive=esp', '-device', 'ramfb', '-device', 'qemu-xhci', '-device', 'usb-kbd',
            '-nic', 'none', '-no-reboot']


def exercise(image, qemu, work, branch, *, recovery=False):
    log = work / f'{branch}.log'
    command = vm_command(image, qemu, work / f'{branch}.fd')
    command += ['-display', 'none', '-serial', f'file:{log}', '-monitor', 'stdio']
    end_marker = b'inputs validated; exiting boot services'
    # Each key waits for the preceding log event. A direction key cancels the timer.
    keys = [('menu: shown 2 entries', 'down'), ('menu: focus xnu', 'up'),
            ('menu: focus android', 'down' if branch == 'xnu' else 'ret')]
    if branch == 'xnu':
        keys.append(('menu: focus xnu', 'ret'))
        if not recovery:
            keys.append(('menu: enter, booting 1', 'ret'))
    cursor = 0
    screenshot = work / f'{branch}.png'
    image_saved = False
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as vm:
        try:
            deadline = time.monotonic() + 60
            while vm.poll() is None and time.monotonic() < deadline:
                data = log.read_bytes() if log.exists() else b''
                if branch != 'default' and keys:
                    event, key = keys[0]
                    index = data.find(event.encode(), cursor)
                    if index != -1:
                        if event == 'menu: enter, booting 1':
                            time.sleep(1.5)  # The confirmation dialog drains queued keys.
                        if not image_saved and ((branch == 'xnu' and event == 'menu: focus xnu') or
                                                (branch == 'android' and event == 'menu: focus android')):
                            time.sleep(0.3)
                            vm.stdin.write(f'screendump "{screenshot.as_posix()}" -f png\n'.encode())
                            image_saved = True
                        vm.stdin.write(f'sendkey {key}\n'.encode())
                        vm.stdin.flush()
                        cursor = index + len(event)
                        keys.pop(0)
                if branch == 'xnu' and end_marker in data:
                    break
                time.sleep(0.1)
            exited_on_reset = vm.poll() == 0
        finally:
            if vm.poll() is None:
                vm.terminate()
            vm.wait(timeout=10)
    data = log.read_bytes() if log.exists() else b''
    required = [b"menu: shown 2 entries, default 0 'android'", b'timeout 8000 ms']
    required.append(b'GOP 800x600  /  Loader v2')
    if not recovery:
        required += [b"boot: entry 'selector'", b'selector.toml']
    if branch == 'default':
        required += [b'menu: timeout', b"boot: entry 'android'", b'action: reset']
    elif branch == 'android':
        required += [b'menu: focus xnu', b'menu: focus android', b'menu: enter, booting 0', b'action: reset']
    else:
        required += [b"boot: entry 'xnu'", end_marker]
        if not recovery:
            required.append(b"menu: confirmed 'xnu'")
    if any(marker not in data for marker in required) or (branch != 'xnu' and not exited_on_reset):
        raise RuntimeError(f'{branch} did not reach the expected state:\n{data[-1200:].decode(errors="replace")}')
    if branch != 'default' and (keys or not screenshot.is_file() or not screenshot.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')):
        raise RuntimeError(f'Missing navigation evidence for {branch}')
    return [log] if branch == 'default' else [log, screenshot]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--preview', action='store_true', help='Show the previously verified ESP in a QEMU window')
    parser.add_argument('--source', type=Path, default=ROOT / 'out/qemu/host-investigation/payload-fixed.img')
    parser.add_argument('--fd', type=Path, default=ROOT / 'out/nx769j/SILICIUM_UEFI.fd')
    parser.add_argument('--selector', type=Path, default=ROOT / 'out/qemu/menu64-lab/Nx769jSelector.efi')
    parser.add_argument('--out', type=Path, default=ROOT / 'out/qemu/menu64-lab')
    parser.add_argument('--qemu', type=Path, default=Path(r'C:\Program Files\qemu'))
    parser.add_argument('--seven-zip', type=Path, default=Path(r'C:\Program Files\7-Zip\7z.exe'))
    parser.add_argument('--recovery-esp', type=Path, help='Exercise an existing dedicated recovery menu ESP')
    args = parser.parse_args()
    if args.recovery_esp:
        work = args.out.resolve()
        work.mkdir(parents=True, exist_ok=False)
        for branch in ('default', 'android', 'xnu'):
            exercise(args.recovery_esp.resolve(), args.qemu, work, branch, recovery=True)
        print('Verified timeout, manual Android selection and XNU handoff')
        return
    if args.preview:
        image = args.out.resolve() / 'qemu64-esp.img'
        if not image.is_file():
            parser.error('Build the host test image before running the preview')
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run(vm_command(image, args.qemu, Path(temp) / 'vars.fd') +
                           ['-display', 'sdl', '-serial', 'stdio', '-monitor', 'none'], check=True)
        return
    if not args.selector.is_file():
        parser.error('Build Nx769jSelector.efi with firmware/menu/build-selector.sh and pass --selector')
    if hashlib.sha256(args.source.read_bytes()).hexdigest() != INPUT_SHA256:
        parser.error('Expected the corrected 20F66 FAT image listed in docs/HOST-VERIFY.md')
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out) as temp:
        work = Path(temp).resolve()
        stage = work / 'stage'
        subprocess.run([args.seven_zip, 'x', '-y', '-tFAT', '-o' + str(stage), args.source],
                       stdout=subprocess.DEVNULL, check=True)
        package = stage / 'EFI/UniXNU'
        shutil.copyfile(args.selector, package / 'Nx769jSelector.efi')
        shutil.copyfile(MENU, package / 'selector.toml')
        shutil.copyfile(ROOT / 'firmware/menu/bootstrap.toml', package / 'unixnu.toml')
        payload = work / 'payload64-lab.img'
        write_volume(stage, payload)
        add_qemu_drivers(stage, args)
        esp = work / 'qemu64-esp.img'
        write_volume(stage, esp)
        logs = [item for branch in ('default', 'android', 'xnu')
                for item in exercise(esp, args.qemu, work, branch)]
        for path in [payload, esp, *logs]:
            path.replace(args.out / path.name)
            print(args.out / path.name)
    for name in ('payload64-lab.img', 'qemu64-esp.img'):
        print(f'{name}: {hashlib.sha256((args.out / name).read_bytes()).hexdigest()}')


if __name__ == '__main__':
    main()
