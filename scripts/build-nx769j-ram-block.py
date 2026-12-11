#!/usr/bin/env python3
"""Build the 20F66 RamBlock archive with blank-only initialization on NX769J."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

TREE = Path(__file__).resolve().parents[1]
CATALOG_SOURCE = '772d47a069c50c9bf92f6c9292668340e005a61d996651033d9af2b6474b897c'
XNU8796_SOURCE = 'ba44fb52e28f8f748b8416756e19cb9debc66f7773417c012d39d1ac51e4e672'


def build(tree, device, source, archive):
    sys.path.insert(0, str(tree / 'scripts'))
    from kernel_target import check_object
    compile_command = runpy.run_path(str(tree / 'scripts/build-nx769j-probes.py'))['compile_command']
    path = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
    record = json.loads(path.read_text().strip().rstrip(','))
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archive.parent) as tmp:
        work = Path(tmp).resolve()
        cpp = work / 'NativeRamBlock.cpp'
        cpp.write_bytes((source / cpp.name).read_text().encode())
        patches = device / 'patches/drivers/RamBlock'
        if hashlib.sha256(cpp.read_bytes()).hexdigest() == CATALOG_SOURCE:
            subprocess.run(['patch', '-s', '-f', '-p1'], cwd=work, check=True,
                           input=(patches / '8796-loader-memory.patch').read_text().encode())
        if hashlib.sha256(cpp.read_bytes()).hexdigest() != XNU8796_SOURCE:
            raise ValueError('Unexpected RamBlock source for XNU 8796')
        subprocess.run(['patch', '-s', '-f', '-p1'], cwd=work, check=True,
                       input=(patches / 'initialize-blank-data.patch').read_text().encode())
        obj = work / 'NativeRamBlock.o'
        command = compile_command(record, obj, cpp)
        command += ['-iquote', str(source), '-I', str(tree / 'build/storage-abi/include'), '-mgeneral-regs-only']
        subprocess.run(command, cwd=record['directory'], check=True)
        check_object(obj.read_bytes(), 'NativeRamBlock')
        staged = work / 'libRamBlock.a'
        subprocess.run(['xcrun', 'ar', 'rcs', staged, obj], check=True)
        staged.replace(archive)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, default=TREE)
    parser.add_argument('--device', type=Path, default=os.environ.get('UNIXNU_DEVICE', TREE))
    parser.add_argument('--source', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    tree = args.tree.resolve()
    build(tree, args.device.resolve(), (args.source or tree / 'drivers/RamBlock').resolve(),
          args.output or tree / 'build/ram-block/libRamBlock.a')
