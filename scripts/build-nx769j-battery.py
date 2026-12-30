#!/usr/bin/env python3
"""Build the NX769J battery service with the target IOKit compile record."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from kernel_target import TRIPLE, check_object  # noqa: E402

DEVICE = Path(os.environ.get('UNIXNU_DEVICE') or ROOT.parent / 'UniXNU-NX769J')
# Resident display already supplies the board owner. Only the standalone
# battery archive below needs its own copy of that translation unit.
SOURCES = (DEVICE / 'package/battery/Nx769jBattery.cpp', DEVICE / 'package/battery/adsp/Survey.cpp',
           DEVICE / 'package/battery/transport/PilService.cpp', DEVICE / 'package/drivers/Nx769jPowerOwner.cpp')
OUT = ROOT / 'build/nx769j-battery'
RECIPE = ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'


def compile_command(record, destination, source, tree=None):
    """The IOPlatformExpert compile line with this source and output, warnings as errors."""
    arguments, command, index = record['arguments'], [], 0
    if arguments.count(record['file']) != 1 or arguments.count('-o') != 1 or '-c' not in arguments:
        raise SystemExit('Invalid IOPlatformExpert compile recipe')
    while index < len(arguments):
        value = arguments[index]
        if value == record['file']:
            command.append(str(source))
        elif value == '-o':
            command.extend(['-o', str(destination)])
            index += 1
        # Never overwrite the source recipe or XNU's incremental dependencies.
        elif value in ('-MF', '-MT', '-MJ', '-MQ', '--serialize-diagnostics', '-serialize-diagnostics'):
            index += 1
        elif value in ('-MD', '-MMD', '-MP') or value.startswith(('-MF', '-MJ', '-MT', '-MQ')):
            pass
        elif value == '-Xclang' and index + 1 < len(arguments) and arguments[index + 1].startswith('-W'):
            index += 1
        elif not value.startswith('-W'):
            command.append(value)
        index += 1
    # The same warning set as build-nx769j-probes.py: XNU's own headers trip the rest.
    command += ['-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-c99-designator',
                '-Wno-reorder-init-list', '-Wno-deprecated-enum-enum-conversion',
                '-Wno-unnecessary-virtual-specifier', '-I', str((tree or ROOT) / '.cache/xnu-work/osfmk')]
    if '-Wno-missing-designated-field-initializers' in arguments:
        command.append('-Wno-missing-designated-field-initializers')
    return command


def write_archive(archive, objects):
    # A GNU long-name table for Nx769jPowerOwner.o makes ld64 skip the
    # whole archive. Rebuild the index and all members in Darwin format.
    ar = (['xcrun', 'ar', 'rcs'] if sys.platform == 'darwin' else
          [os.getenv('LLVM_AR', 'llvm-ar'), '--format=darwin', 'rcsD'])
    archive.unlink(missing_ok=True)
    subprocess.run([*ar, archive, *objects], check=True)


def main():
    if os.environ.get('XNU_RESIDENT_DRIVERS')=='1':
        print('NX769J resident battery/ADSP deferred: fresh implementation required')
        return
    for source in SOURCES:
        if not source.is_file():
            raise SystemExit(f'{source} missing')
    OUT.mkdir(parents=True, exist_ok=True)
    objects = []
    record = json.loads(RECIPE.read_text().strip().rstrip(','))
    for source in SOURCES:
        name = source.stem
        destination = OUT / f'{name}.o'
        command = compile_command(record, destination, source)
        if source.name in ('Survey.cpp', 'Nx769jBattery.cpp'):
            # Startup-only observer and publication glue: size matters because the
            # strict D94AP prelink layout has a bounded __PRELINK_TEXT hole.
            command.append('-Oz')
        (OUT / f'{name}-compile-command.json').write_text(json.dumps(command, indent=2) + '\n')
        result = subprocess.run(command, cwd=record['directory'], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        (OUT / f'{name}-compile.log').write_text(result.stdout)
        if result.returncode:
            raise SystemExit(result.stdout[-3500:])
        check_object(destination.read_bytes(), name)
        objects.append(destination)
    write_archive(OUT / 'libNX769JBattery.a', objects)
    print(f'NX769J battery: -Werror build and {TRIPLE} object audit passed')


if __name__ == '__main__':
    main()
