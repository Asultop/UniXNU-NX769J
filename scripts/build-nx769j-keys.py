#!/usr/bin/env python3
"""Build the NX769J side-key driver with the target IOKit compile record."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get('NX769J_KEYS_TREE') or Path(__file__).resolve().parents[1]).resolve()
sys.path.insert(0, str(ROOT / 'scripts'))
from kernel_target import TRIPLE, check_object  # noqa: E402

DEVICE = Path(os.environ.get('UNIXNU_DEVICE') or ROOT.parent / 'UniXNU-NX769J')
SOURCES = (DEVICE / 'package/keys/Nx769jKeys.cpp',)
OUT = Path(os.environ.get('NX769J_KEYS_OUT') or ROOT / 'build/nx769j-keys').resolve()
RECIPE = ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'


def compile_command(record, destination, source):
    """The IOPlatformExpert compile line with this source and output, warnings as errors."""
    arguments, command, index = record['arguments'], [], 0
    while index < len(arguments):
        value = arguments[index]
        if value == record['file']:
            command.append(str(source))
        elif value in ('-MJ', '-MF', '-MT', '-MQ', '--serialize-diagnostics'):
            index += 1
        elif value in ('-MD', '-MMD', '-MP'):
            pass
        elif value == '-o':
            command.extend(['-o', str(destination)])
            index += 1
        elif value == '-Xclang' and arguments[index + 1].startswith('-W'):
            index += 1
        elif not value.startswith('-W'):
            command.append(value)
        index += 1
    if os.environ.get('UNIXNU_IPSW_BUILD') == '24A446':
        command.append('-DNX769J_KEY_MONITOR=1')
        local = os.environ.get('NX769J_LOCAL_POWER', '0')
        if local not in ('0', '1') or (local == '1' and os.environ.get('XNU_RESIDENT_IO') != '1'):
            raise ValueError('Local power requires the 24A446 resident key observer')
        pulse = os.environ.get('NX769J_FAN_PULSE', '0')
        if pulse not in ('0', '1') or (pulse == '1' and
                (local != '1' or os.environ.get('NX769J_HFS_SHADOW') != '1')):
            raise ValueError('Fan pulse requires the resident shadow and local power observer')
        auto = os.environ.get('NX769J_FAN_AUTO', '0')
        touch = os.environ.get('NX769J_FAN_TOUCH', '0')
        if touch not in ('0', '1') or (touch == '1' and auto != '1'):
            raise ValueError('Touch cooling requires automatic cooling')
        persistent = (os.environ.get('NX769J_HFS_SHADOW') == '0' and
                      os.environ.get('NX769J_HFS_16G') == '1' and
                      os.environ.get('NX769J_HFS_BV4') == '1' and
                      os.environ.get('NX769J_APFS_APP_ALIAS') == '1')
        if auto not in ('0','1') or (auto == '1' and
                (local != '1' or pulse != '0' or
                 (os.environ.get('NX769J_HFS_SHADOW') != '1' and not persistent))):
            raise ValueError('Automatic cooling requires a supervised Data profile without the pulse')
        if auto == '1':
            command.append('-DNX769J_FAN_AUTO=1')
            if touch == '1':
                command.append('-DNX769J_FAN_TOUCH=1')
            if persistent:
                command.append('-DNX769J_HFS_16G=1')
        if pulse == '1':
            command.append('-DNX769J_FAN_PULSE=1')
        if local == '1':
            command.append('-DNX769J_LOCAL_POWER=1')
        if os.environ.get('XNU_NATIVE_LEGACY_DISPLAY') == '1' or os.environ.get('XNU_RESIDENT_IO') == '1':
            command.append('-DNX769J_KEY_HID=1')
    # The same warning set as build-nx769j-probes.py: XNU's own headers trip the rest.
    return command + ['-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-c99-designator',
                      '-Wno-missing-designated-field-initializers', '-Wno-reorder-init-list',
                      '-Wno-deprecated-enum-enum-conversion',
                      '-Wno-unnecessary-virtual-specifier', '-I', str(ROOT / '.cache/xnu-work/osfmk')]


def check_clock(obj):
    # Darwin assembly treats a semicolon as a comment after ISB. An output
    # constraint alone cannot prove the physical counter was actually read.
    objdump = ['llvm-objdump'] if shutil.which('llvm-objdump') else ['xcrun', 'llvm-objdump']
    code = subprocess.check_output([*objdump, '-d', str(obj)], text=True)
    if not re.search(r'\bisb\s*\n[^\n]*\bmrs\s+x\d+,\s*cntpct_el0\b', code, re.I):
        raise ValueError('Resident PMK8550 clock missing the ordered CNTPCT_EL0 read')
    if not re.search(r'\bmrs\s+x\d+,\s*cntfrq_el0\b', code, re.I):
        raise ValueError('Resident PMK8550 clock missing the counter frequency')


def main():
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
        (OUT / f'{name}-compile-command.json').write_text(json.dumps(command, indent=2) + '\n')
        result = subprocess.run(command, cwd=record['directory'], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        (OUT / f'{name}-compile.log').write_text(result.stdout)
        if result.returncode:
            raise SystemExit(result.stdout[-3500:])
        check_object(destination.read_bytes(), name)
        if os.environ.get('XNU_RESIDENT_IO') == '1' and name == 'Nx769jKeys':
            check_clock(destination)
        objects.append(destination)
    if os.environ.get('XNU_RESIDENT_IO') == '1':
        objects.extend(resident_hid(record))
    archive = OUT / 'libNX769JKeys.a'
    archive.unlink(missing_ok=True)
    subprocess.run(['xcrun', 'ar', 'rcs', archive, *objects], check=True)
    print(f'NX769J keys: -Werror build and {TRIPLE} object audit passed')


def resident_hid(record):
    """Compile NativeHidInput and bind IOHIDDevice to the relocated donor family."""
    import runpy
    import shutil
    import tempfile
    kernel = Path(os.environ['NX769J_HID_KERNEL'])
    slide = int(os.environ['NX769J_HID_SLIDE'], 0)
    fixture = json.loads((DEVICE / 'scripts/hid-device-24A446-d94ap.json').read_text())
    compiler = runpy.run_path(str(DEVICE / 'scripts/build-nx769j-battery.py'))['compile_command']
    objects = []
    with tempfile.TemporaryDirectory(prefix='hid-headers-', dir=OUT) as temp_name:
        temp = Path(temp_name)
        for directory, name in (('IOHIDFamily', 'hid'), ('IOHIDSystem/IOKit/hidsystem', 'hidsystem')):
            include = temp / 'IOKit' / name
            include.mkdir(parents=True)
            for path in sorted((ROOT / 'refer/IOHIDFamily' / directory).glob('*.h')):
                shutil.copyfile(path, include / path.name)
        graphics = temp / 'IOKit/graphics'
        graphics.mkdir(parents=True)
        shutil.copyfile(DEVICE / 'package/hid/IOGraphicsTypes.h', graphics / 'IOGraphicsTypes.h')
        driverkit = temp / 'HIDDriverKit'
        driverkit.mkdir()
        (driverkit / 'IOHIDDevice.h').write_text(
            '#pragma once\n'
            '#define IOHIDDevice_Methods virtual kern_return_t Dispatch(const IORPC rpc) APPLE_KEXT_OVERRIDE;\n'
            '#define IOHIDDevice_KernelMethods\n')
        hid_object = OUT / 'NativeHidInput.o'
        command = compiler(record, hid_object, DEVICE / 'package/keys/NativeHidInput.cpp', ROOT) + [
            '-I', str(temp), '-I', str(ROOT / '.cache/fakeroot/usr/include'),
            '-idirafter', str(ROOT / '.cache/fakeroot/System/Library/Frameworks/Kernel.framework/Versions/A/PrivateHeaders'),
            '-DNX769J_HID_27=1', '-Wno-missing-field-initializers']
        result = subprocess.run(command, cwd=record['directory'], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        (OUT / 'NativeHidInput-compile.log').write_text(result.stdout)
        if result.returncode:
            raise SystemExit(result.stdout[-3500:])
        check_object(hid_object.read_bytes(), 'NativeHidInput')
        # Keep the NativeHidInput MetaClass constructor out of kernel C++ init.
        # nx769j_hid_start registers it after IOHIDDevice exists.
        hid_late = OUT / 'NativeHidInput.late.o'
        subprocess.run([sys.executable, '-B', str(DEVICE / 'scripts/macho-object-edit.py'),
                        '--empty-section=__DATA,__mod_init_func',
                        '--globalize-symbol=__GLOBAL__sub_I_NativeHidInput.cpp',
                        str(hid_object), str(hid_late)], check=True)
        check_object(hid_late.read_bytes(), 'NativeHidInput.late')
        objects.append(hid_late)
    family = OUT / 'Nx769jHidFamily.o'
    crec = json.loads((ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json').read_text().strip().rstrip(','))
    command = compiler(crec, family, DEVICE / 'package/hid/Nx769jHidFamily.c', ROOT)
    result = subprocess.run(command, cwd=crec['directory'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (OUT / 'Nx769jHidFamily-compile.log').write_text(result.stdout)
    if result.returncode:
        raise SystemExit(result.stdout[-3500:])
    check_object(family.read_bytes(), 'Nx769jHidFamily')
    objects.append(family)
    objects.extend(hid_bindings(fixture, slide, kernel))
    return objects


def hid_bindings(fixture, slide, kernel):
    data_symbols = {'__ZN11IOHIDDevice10gMetaClassE', '__ZTV11IOHIDDevice'}
    text, addresses = '.text\n.p2align 2\n', ''
    for name, va in sorted(fixture['bindings'].items()):
        target = int(va, 16) + slide
        if name in data_symbols:
            addresses += f'.globl {name}\n.set {name}, {target:#x}\n'
        else:
            addresses += f'.globl {name}.original\n.set {name}.original, {target:#x}\n'
            text += f'.globl {name}\n{name}:\n bti c\n b {name}.original\n'
    (OUT / 'hid-bindings.S').write_text(text)
    (OUT / 'hid-addresses.S').write_text(addresses)
    objects = []
    for stem in ('hid-bindings', 'hid-addresses'):
        dest = OUT / (stem + '.o')
        subprocess.run(['xcrun', 'clang', '-target', TRIPLE, '-c', str(OUT / (stem + '.S')), '-o', str(dest)], check=True)
        check_object(dest.read_bytes(), stem)
        objects.append(dest)
    if not kernel.is_file():
        raise SystemExit('resident kernel for HID slide is missing')
    return objects


if __name__ == '__main__':
    main()
