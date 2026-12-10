#!/usr/bin/env python3
"""Check the pinned 20F66 progress payload on Windows QEMU virt with no handset storage."""
import argparse
import re
import runpy
import subprocess
import time
from pathlib import Path

# Virtual symbol addresses from llvm-nm on the pinned source kernel before instrumentation.
ARM_INIT = '0xfffffff007a15804'
KERNEL_BOOTSTRAP = '0xfffffff0072dffa4'


def exercise(image, qemu, work, mode, checkpoints=(ARM_INIT, KERNEL_BOOTSTRAP)):
    lab = runpy.run_path(str(Path(__file__).with_name('verify-menu64-payload.py')))
    log = work / f'{mode}.log'
    trace = work / 'kernel.trace'
    command = lab['vm_command'](image, qemu, work / f'{mode}.fd')
    command += ['-display', 'none', '-serial', f'file:{log}', '-monitor', 'stdio']
    if mode == 'kernel':
        command += ['-d', 'in_asm', '-dfilter', ','.join(f'{pc}+4' for pc in checkpoints), '-D', str(trace)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as vm:
        def monitor(line):
            vm.stdin.write((line + '\n').encode())
            vm.stdin.flush()

        phase = 0
        deadline = time.monotonic() + 60
        try:
            while time.monotonic() < deadline:
                text = log.read_text(errors='replace') if log.exists() else ''
                if mode == 'kernel' and 'inputs validated; exiting boot services' in text and trace.exists():
                    executed = trace.read_text(errors='replace')
                    if all(re.search(rf'^{pc}:', executed, re.M) for pc in checkpoints):
                        if 'command line: -v debug=0x8' not in text:
                            raise RuntimeError('Unexpected kernel command line')
                        print('Executed _arm_init and _kernel_bootstrap')
                        return
                if mode == 'shutdown':
                    if phase == 0 and "menu: shown 2 entries, default 0 'xnu'" in text:
                        monitor('sendkey down')
                        time.sleep(0.5)  # This firmware logs selection only on Enter.
                        monitor('sendkey ret')
                        phase = 2
                    elif phase == 2 and 'menu: enter, booting 1' in text:
                        time.sleep(1)  # The confirmation dialog drains previously queued keys.
                        monitor('sendkey ret')
                        phase = 3
                    if vm.poll() == 0 and "menu: confirmed 'shutdown'" in text and 'action: shutdown' in text:
                        print('Confirmed shutdown and QEMU exited')
                        return
                if vm.poll() is not None:
                    break
                time.sleep(0.12)
            raise RuntimeError(f'{mode} checkpoint missing. See {work}')
        finally:
            if vm.poll() is None:
                vm.terminate()
            vm.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--esp', type=Path, required=True)
    parser.add_argument('--qemu', type=Path, default=Path('C:/Program Files/qemu'))
    parser.add_argument('--out', type=Path, required=True, help='New directory for logs and variable stores')
    parser.add_argument('--kernel-checkpoints', nargs=2, metavar=('ARM_INIT', 'KERNEL_BOOTSTRAP'),
                        default=(ARM_INIT, KERNEL_BOOTSTRAP), help='Hex addresses from the linked kernel symbols')
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    for mode in ('kernel', 'shutdown'):
        exercise(args.esp.resolve(), args.qemu, args.out, mode, args.kernel_checkpoints)


if __name__ == '__main__':
    main()
