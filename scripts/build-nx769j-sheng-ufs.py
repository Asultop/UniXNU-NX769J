#!/usr/bin/env python3
"""Build ShengUfs for the NX769J dedicated GPT root partition."""
import argparse
import json
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TREE = Path(__file__).resolve().parents[1]


def stage_source(source, work):
    # The lock and catalog revisions share this exact GPT selector. Keep the
    # component's CRC, overlap, duplicate-name and manifest checks intact.
    layout = (source / 'RootLayout.h').read_text()
    selector = 'static const char wanted[] = "userdata";'
    if layout.count(selector) != 1:
        raise ValueError('Unrecognized ShengUfs GPT selector in RootLayout.h')
    layout = layout.replace(selector, 'static const char wanted[] = "unixnu";')
    for message in ('duplicate userdata partition', 'no userdata partition', 'userdata first block read'):
        layout = layout.replace(message, message.replace('userdata', 'unixnu'))
    (work / 'RootLayout.h').write_text(layout)
    implementation = source / 'NativeUfs.cpp'
    if implementation.read_text().count('#include "RootLayout.h"') != 1:
        raise ValueError('ShengUfs no longer includes the expected GPT parser')
    return Path(shutil.copyfile(implementation, work / implementation.name))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, default=TREE)
    parser.add_argument('--output', type=Path, help='override the archive path for an isolated build')
    args = parser.parse_args()
    tree = args.tree.resolve()
    sys.path.insert(0, str(tree / 'scripts'))
    from kernel_target import ARCH, check_object
    if ARCH != 'arm64':
        raise SystemExit('The NX769J 20F66 root driver requires the arm64 kernel target')
    compile_command = runpy.run_path(str(tree / 'scripts/build-nx769j-probes.py'))['compile_command']
    record = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
    recipe = json.loads(record.read_text().strip().rstrip(','))
    source = tree / 'drivers/ShengUfs'
    archive = args.output or tree / 'build/sheng-ufs/libShengUfs.a'
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archive.parent) as temp:
        work = Path(temp).resolve()
        cpp = stage_source(source, work)
        obj = work / 'NativeUfs.o'
        command = compile_command(recipe, obj, cpp)
        command += ['-iquote', str(source), '-I', str(tree / 'build/storage-abi/include'),
                    '-I', str(tree / 'kits/VerifiedRoot/include'), '-I', str(tree / 'drivers/VirtioMmioBlock'),
                    '-DNATIVE_VERIFIED_BLOCK=1', '-DNATIVE_VERIFIED_BLOCK_MULTI_POLICY=1', '-mgeneral-regs-only']
        subprocess.run(command, cwd=recipe['directory'], check=True)
        check_object(obj.read_bytes(), 'NativeUfs')
        staged = work / 'libShengUfs.a'
        subprocess.run(['xcrun', 'ar', 'rcs', staged, obj], check=True)
        staged.replace(archive)
    print(f'ShengUfs: GPT partition unixnu, archive {archive}')


if __name__ == '__main__':
    main()
