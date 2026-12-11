#!/usr/bin/env python3
"""Build the NX769J normal-boot shim with Android NDK LLVM and dtc's libfdt."""
import argparse
from pathlib import Path
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'firmware/power-on'


def build(llvm_bin, libfdt, out):
    suffix = '.exe' if os.name == 'nt' else ''
    sources = [SRC / name for name in ('entry.S', 'entry.c', 'string.c')]
    sources += [libfdt / (name + '.c') for name in ('fdt', 'fdt_ro', 'fdt_check', 'fdt_addresses')]
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        elf = Path(tmp) / 'entry.elf'
        subprocess.run([llvm_bin / ('clang' + suffix), '--target=aarch64-linux-android30', '-Os',
                        '-march=armv8-a+crc', '-mstrict-align', '-mgeneral-regs-only', '-fno-pic', '-fno-pie', '-fno-stack-protector',
                        '-ffreestanding', '-fno-builtin', '-ffunction-sections', '-fdata-sections',
                        '-nostdlib', '-static', '-Wl,--gc-sections,--build-id=none', '-Xlinker', '-T',
                        '-Xlinker', SRC / 'entry.ld', '-I', libfdt, '-I',
                        ROOT / 'firmware/Platforms/ZTE/nx769jPkg/Include', *sources, '-o', elf], check=True)
        binary = Path(tmp) / 'entry.bin'
        subprocess.run([llvm_bin / ('llvm-objcopy' + suffix), '-O', 'binary', elf, binary], check=True)
        os.link(binary, out)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ('llvm-bin', 'libfdt', 'out'):
        cli.add_argument('--' + arg, type=Path, required=True)
    args = cli.parse_args()
    build(args.llvm_bin, args.libfdt, args.out)
