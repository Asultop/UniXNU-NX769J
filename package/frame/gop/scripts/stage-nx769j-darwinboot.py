#!/usr/bin/env python3
"""Embed the NX769J early console into the staged DarwinBoot component.

The 24A446 firmware build compiles DarwinBootPkg from {tree}/drivers/DarwinBoot.
That component carries no board code, so the physical console that publishes the
handoff arguments cannot exist in it until this port puts it there. The pieces
are already in this repository:

  patches/drivers/DarwinBoot/nx769j-usb-firmware-observation.patch  USB console
  patches/drivers/DarwinBoot/nx769j-early-cdc.patch                  observer call
  firmware/early-cdc/{Entry.S,Observer.c,Handoff.h,Launch.h}          the observer
  package/usb/{Dwc3.c,QcomUsbQualify.c,QcomUsbDmaDomain.c,Nx769jEdl.c} what it drives

scripts/build-nx769j-early-cdc.py already builds that observer and stages a
DarwinBoot copy with it. This script builds a private copy for the assembled tree. The
catalog component is a symlink and must never be modified through it.

The observer needs clang, ld.lld and llvm-objcopy that accept
--target=aarch64-none-elf. Pass --llvm-bin, set NX769J_LLVM_BIN, or have those
three on PATH; Homebrew's llvm and the Android NDK both qualify, Xcode alone does
not because it ships no ld.lld.
"""
import argparse
import hashlib
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

COMPONENT = Path('drivers/DarwinBoot')
DRIVER = Path('DarwinBootPkg/Driver')
LLVM_CANDIDATES = ('/usr/local/opt/llvm/bin', '/opt/homebrew/opt/llvm/bin')


def resolve_llvm(given):
    for candidate in ([given] if given else []) + [os.environ.get('NX769J_LLVM_BIN')] + list(LLVM_CANDIDATES):
        if not candidate:
            continue
        path = Path(candidate)
        if all((path / tool).is_file() for tool in ('clang', 'ld.lld', 'llvm-objcopy')):
            return path
    for tool in ('clang', 'ld.lld', 'llvm-objcopy'):
        if shutil.which(tool) is None:
            raise SystemExit(f'stage-darwinboot: no {tool}; pass --llvm-bin or set NX769J_LLVM_BIN')
    return None


def prepare_source(component, work):
    """Accept clean sources or the exact legacy observer left in the catalog checkout."""
    package = Path('DarwinBootPkg')
    shutil.copytree(component / package, work / package)
    if b'NxStartObserver' not in (work / DRIVER / 'DarwinBoot.c').read_bytes():
        return
    for name, digest in (
            ('DarwinBoot.c', '2dc93385a92b3cedb4d8bbfc0c1d838f4673004e881b341c5d61d53259eaf959'),
            ('Entry.S', '5dc506258af81842ec3c7ba313abc57609b2762927156b765b7cf388cd8c06e9')):
        path = work / DRIVER / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f'Unexpected staged {name}. Select a clean DarwinBoot source.')
        path.write_bytes(subprocess.check_output(
            ['git', '-C', component, 'show', f'HEAD:{DRIVER.as_posix()}/{name}']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, default=Path.cwd())
    parser.add_argument('--llvm-bin', type=Path)
    parser.add_argument('--fan-auto', action='store_true')
    args = parser.parse_args()
    tree = args.tree.resolve()
    device = Path(os.environ.get('UNIXNU_DEVICE') or tree).resolve()
    component = tree / COMPONENT
    if not component.is_symlink() or not (component / DRIVER / 'DarwinBoot.c').is_file():
        raise SystemExit('stage-darwinboot: expected an assembled DarwinBoot component symlink')
    source = component.resolve()
    cache = tree / '.nx769j-darwinboot'
    if source.parent == cache:
        source = (source / 'source').resolve(strict=True)
    cache.mkdir(exist_ok=True)
    tools = runpy.run_path(str(device / 'scripts/build-nx769j-early-cdc.py'))
    llvm = resolve_llvm(args.llvm_bin)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        work = Path(tmp)
        base = work / 'base'
        prepare_source(source, base)
        patch = device / 'patches/drivers/DarwinBoot/nx769j-usb-firmware-observation.patch'
        subprocess.run(['git', 'apply', '--whitespace=nowarn', patch], cwd=base, check=True,
                       env={**os.environ, 'GIT_CEILING_DIRECTORIES': str(work)})
        blob = tools['build'](work / 'observer.bin', llvm, fan_auto=args.fan_auto)
        staged = work / 'staged'
        tools['stage'](blob, base, staged)
        driver = staged / DRIVER
        text = (driver / 'DarwinBoot.c').read_text()
        if 'NxObserverWindow (' not in text or text.count(' * Video[4], Mailbox);') != 2:
            raise ValueError('Missing split-window observer handoff')
        digest = hashlib.sha256()
        for path in sorted(staged.rglob('*')):
            if path.is_file():
                digest.update(path.relative_to(staged).as_posix().encode() + b'\0')
                digest.update(hashlib.sha256(path.read_bytes()).digest())
        target = cache / digest.hexdigest()
        if not target.exists():
            (staged / 'source').symlink_to(source, target_is_directory=True)
            staged.rename(target)
        else:
            import filecmp
            for path in staged.rglob('*'):
                if path.is_file() and not filecmp.cmp(path, target / path.relative_to(staged), shallow=False):
                    raise ValueError('Modified staged DarwinBoot component')
        link = work / 'link'
        link.symlink_to(target, target_is_directory=True)
        link.replace(component)
    print(f'stage-darwinboot: embedded a {len(blob)}-byte observer in {target}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
