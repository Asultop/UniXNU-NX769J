#!/usr/bin/env python3
"""Build the NX769J physical console and stage a private DarwinBoot source tree."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / 'firmware/early-cdc'
USB = ROOT / 'package/usb'


def build(out, llvm=None, *, fan_auto=False):
    def tool(name):
        return str(llvm / name) if llvm else name

    sources = [FIRMWARE / 'Entry.S', FIRMWARE / 'Observer.c']
    sources.extend(USB / name for name in ('Dwc3.c', 'QcomUsbQualify.c', 'QcomUsbDmaDomain.c', 'Nx769jEdl.c'))
    with tempfile.TemporaryDirectory() as tmp:
        objs = []
        for source in sources:
            obj = Path(tmp) / (source.stem + '.o')
            subprocess.run([tool('clang'), '--target=aarch64-none-elf', '-Os', '-ffreestanding',
                            '-fno-builtin', '-mgeneral-regs-only', '-mstrict-align', '-fpie',
                            '-ffunction-sections', '-fdata-sections', '-fvisibility=hidden',
                            '-fno-stack-protector', '-Wall', '-Werror', '-DNX769J_DUAL_CDC=1', '-I', USB,
                            *(['-DNX769J_FAN_AUTO=1'] if fan_auto else []),
                            '-c', source, '-o', obj], check=True)
            objs.append(obj)
        elf = Path(tmp) / 'monitor.elf'
        subprocess.run([tool('ld.lld'), '-pie', '--no-dynamic-linker', '--gc-sections',
                        '-T', FIRMWARE / 'Observer.ld', *objs, '-o', elf], check=True)
        subprocess.run([tool('llvm-objcopy'), '-O', 'binary', elf, out], check=True)
    return out.read_bytes()


def stage(raw, src, dest):
    if dest.exists():
        raise ValueError('Use a new directory for the staged loader')
    if src.resolve() in dest.resolve().parents:
        raise ValueError('Keep the staged loader outside the input tree')
    pkg = Path('DarwinBootPkg/Driver')
    if not (src / pkg / 'DarwinBoot.c').is_file():
        raise ValueError('Expected the root of a DarwinBoot checkout')
    shutil.copytree(src / 'DarwinBootPkg', dest / 'DarwinBootPkg')
    patch = ROOT / 'patches/drivers/DarwinBoot/nx769j-early-cdc.patch'
    entry = dest / pkg / 'Entry.S'
    modern = '.Ldarwin_enter_start:' in entry.read_text()
    options = ['--exclude=DarwinBootPkg/Driver/Entry.S'] if modern else []
    env = {**os.environ, 'GIT_CEILING_DIRECTORIES': str(dest.resolve().parent)}
    subprocess.run(['git', 'apply', '--whitespace=nowarn', *options, str(patch)],
                   cwd=dest, check=True, env=env)
    if modern:
        subprocess.run(['git', 'apply', str(patch.with_name('nx769j-entry-e27fa7b0.patch'))],
                       cwd=dest, check=True, env=env)
    if 'NxStartObserver (Observer)' not in (dest / pkg / 'DarwinBoot.c').read_text(encoding='utf8'):
        raise RuntimeError('DarwinBoot observer patch did not apply')
    for name in ['Handoff.h', 'Launch.h']:
        shutil.copyfile(FIRMWARE / name, dest / pkg / name)
    lines = [', '.join(f'0x{x:02x}' for x in raw[i:i+16]) for i in range(0, len(raw), 16)]
    (dest / pkg / 'Observer.inc').write_text(',\n'.join(lines) + '\n', encoding='ascii')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--llvm-bin', type=Path)
    parser.add_argument('--binary', required=True, type=Path)
    parser.add_argument('--darwinboot', type=Path)
    parser.add_argument('--stage', type=Path)
    args = parser.parse_args()
    if bool(args.darwinboot) != bool(args.stage):
        parser.error('Pass --darwinboot and --stage together')
    blob = build(args.binary, args.llvm_bin)
    if args.stage:
        stage(blob, args.darwinboot, args.stage)
    print(f'NX769J physical console: {len(blob)} bytes')
