#!/usr/bin/env python3
"""Build the NX769J CPU and platform power probes with the target IOKit compile record."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from kernel_target import TRIPLE, check_object  # noqa: E402

DEVICE = Path(os.environ.get('UNIXNU_DEVICE') or ROOT.parent / 'UniXNU-NX769J')
SOURCES = (DEVICE / 'package/cpu/SmpReport.cpp', DEVICE / 'package/cpu/CpuDvfs.cpp',
           DEVICE / 'package/Nx769jPlatformPower.cpp')
OUT = ROOT / 'build/nx769j-probes'
RECIPE = ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'


def compile_command(record, destination, source):
    """The IOPlatformExpert compile line with this source and output, warnings as errors."""
    arguments, command, index = record['arguments'], [], 0
    while index < len(arguments):
        value = arguments[index]
        if value == record['file']:
            command.append(str(source))
        elif value == '-o':
            command.extend(['-o', str(destination)])
            index += 1
        elif value == '-Xclang' and arguments[index + 1].startswith('-W'):
            index += 1
        elif not value.startswith('-W'):
            command.append(value)
        index += 1
    # The same warning set as build-arm-driver.py: XNU's own headers trip the rest.
    return command + ['-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-c99-designator',
                      '-Wno-reorder-init-list', '-Wno-deprecated-enum-enum-conversion',
                      '-Wno-unnecessary-virtual-specifier', '-I', str(ROOT / '.cache/xnu-work/osfmk')]


def main():
    for source in SOURCES:
        if not source.is_file():
            raise SystemExit(f'{source} missing')
    OUT.mkdir(parents=True, exist_ok=True)
    slots = [f'NX_OPAQUE({slot})' for slot in range(177, 324)]
    slots[311 - 177:313 - 177] = ['NX_AON()']
    (OUT / 'Nx769jPmgrSlots.inc').write_text('\n'.join(slots) + '\n')
    objects = []
    record = json.loads(RECIPE.read_text().strip().rstrip(','))
    for source in SOURCES:
        name = source.stem
        destination = OUT / f'{name}.o'
        command = compile_command(record, destination, source)
        if name == 'Nx769jPlatformPower':
            command.extend(['-I', str(OUT)])
        (OUT / f'{name}-compile-command.json').write_text(json.dumps(command, indent=2) + '\n')
        result = subprocess.run(command, cwd=record['directory'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        (OUT / f'{name}-compile.log').write_text(result.stdout)
        if result.returncode:
            raise SystemExit(result.stdout[-3500:])
        check_object(destination.read_bytes(), name)
        if name == 'Nx769jPlatformPower':
            # ApplePMGR is not registered during the built-in C++ init pass.
            late = OUT / 'Nx769jPlatformPower.late.o'
            subprocess.run(['llvm-objcopy', '--remove-section=__DATA,__mod_init_func',
                            '--globalize-symbol=__GLOBAL__sub_I_Nx769jPlatformPower.cpp',
                            str(destination), str(late)], check=True)
            check_object(late.read_bytes(), name)
            destination = late
        objects.append(destination)
    # 20F66 original factory at its final collection address. The board prelink
    # step verifies this external symbol against the exact supplied kernelcache.
    assembly = OUT / 'pmgr-factory.S'
    bindings = {'_nx769j_original_pmgr_nub_create': 0xfffffff00468b3dc,
                '_nx769j_original_pmgr_nub_read': 0xfffffff00468d83c,
                '_nx769j_original_pmgr_nub_write': 0xfffffff00468bec4,
                '__ZN9ApplePMGRC2EPK11OSMetaClass': 0xfffffff00465f03c,
                '__ZN9ApplePMGRD2Ev': 0xfffffff00465f174,
                '__ZN9ApplePMGR10gMetaClassE': 0xfffffff006a07410}
    assembly.write_text(''.join(f'.globl {n}\n.set {n}, {v:#x}\n' for n, v in bindings.items()))
    factory = OUT / 'pmgr-factory.o'
    subprocess.run(['xcrun', 'clang', '-target', TRIPLE, '-Werror', '-Wno-incompatible-sysroot',
                    '-c', str(assembly), '-o', str(factory)], check=True)
    objects.append(factory)
    archive = OUT / 'libNX769JProbes.a'
    archive.unlink(missing_ok=True)
    subprocess.run(['xcrun', 'ar', 'rcs', archive, *objects], check=True)
    print(f'NX769J probes: -Werror build and {TRIPLE} object audit passed')


if __name__ == '__main__':
    main()
