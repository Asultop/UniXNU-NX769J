#!/usr/bin/env python3
"""Compile package/KeyStoreBoard.cpp, the board side of AppleKeyStoreState, into an archive the kernel links.

drivers/AppleKeyStoreState (component:AppleKeyStoreState) builds the AppleKeyStore stand-in itself; it calls
native_aks_* hooks and needs someone to publish it. KeyStoreBoard.cpp supplies both. It is compiled with the same
kernel compile record build-arm-driver.py uses, so the object matches the kernel ABI.

The merged 2051df32 component supplies the iOS selectors and keybag policy.
Use its catalog object without any source overlay. The two historical board
patches apply only to the 309cf585 preimage. Both paths defer the constructor
until the board publishes the service.

Output: build/nx769j-keystore/libNX769JKeyStore.a, linked by CONFIG_XNU_EXTRA_LD_ARCHIVES.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from kernel_target import TRIPLE, check_object  # noqa: E402

DEVICE = Path(os.environ.get('UNIXNU_DEVICE') or ROOT.parent / 'UniXNU-NX769J')
SOURCE = DEVICE / 'package/KeyStoreBoard.cpp'
PATCHES = (
    DEVICE / 'patches/drivers/AppleKeyStoreState/nx769j-ios-user-bag.patch',
    DEVICE / 'patches/drivers/AppleKeyStoreState/nx769j-ios-aks-selectors.patch',
)
MAINLINE_SOURCE = 'df9270e7ebd486f9648e578027edcf4dabf1eeb13bdc867c0d4b27e7da545ca2'
LEGACY_SOURCE = '5aaeb4fd7ca07058a5a146466ecd3770f8fb983d3336f70e17a7771aecccd37c'
OUT = ROOT / 'build/nx769j-keystore'
RECIPE = ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
STATE_SOURCE_CANDIDATES = (
    ROOT / 'drivers/AppleKeyStoreState/NativeKeyStoreEvents.cpp',
    ROOT / 'tree/drivers/AppleKeyStoreState/NativeKeyStoreEvents.cpp',
)


def compile_command(record, source, destination, extra=()):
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
                      '-Wno-unnecessary-virtual-specifier',
                      '-Wno-missing-designated-field-initializers',
                      '-I', str(ROOT / '.cache/xnu-work/osfmk'),
                      *extra]


def find_state_source():
    for path in STATE_SOURCE_CANDIDATES:
        if path.is_file():
            return path
    raise SystemExit('AppleKeyStoreState NativeKeyStoreEvents.cpp missing; fetch the catalog component first')


def state_revision(source):
    fingerprint = hashlib.sha256(source.read_bytes().replace(b'\r\n', b'\n')).hexdigest()
    if fingerprint == MAINLINE_SOURCE:
        return '2051df32'
    if fingerprint == LEGACY_SOURCE:
        return '309cf585'
    raise SystemExit(f'Unreviewed AppleKeyStoreState source {fingerprint}')


def state_object(record, catalog_events):
    source = find_state_source()
    revision = state_revision(source)
    if revision == '309cf585':
        return rebuild_state_object(record, source)

    # The catalog compiler saw all native component headers. An old board
    # preimage would replace current selector and keybag handling.
    command = json.loads(catalog_events.with_name('compile-command.json').read_bytes())
    if (not isinstance(command, list) or command.count(str(source)) != 1 or
            command.count('-o') != 1 or command[command.index('-o') + 1:][:1] != [str(catalog_events)] or
            'XNU_TARGET_OS_IOS' not in command or f'--target={TRIPLE}' not in command):
        raise SystemExit('AppleKeyStoreState catalog compilation mismatch')
    obj = catalog_events.read_bytes()
    check_object(obj, 'NativeKeyStoreEvents')
    if not all(name in obj for name in (b'_native_aks_query_keybag_state\0',
                                         b'_native_aks_device_id\0',
                                         b'__GLOBAL__sub_I_NativeKeyStoreEvents.cpp\0')):
        raise SystemExit('AppleKeyStoreState catalog object mismatch')
    (OUT / 'aks-patch.log').write_text(f'AppleKeyStoreState {revision} native catalog object, no overlays\n')
    return catalog_events


def rebuild_state_object(record, source):
    missing = [str(path) for path in PATCHES if not path.is_file()]
    if missing:
        raise SystemExit('AppleKeyStoreState patch missing: ' + ', '.join(missing))
    source_dir = OUT / 'apple-key-store-state'
    if source_dir.exists():
        shutil.rmtree(source_dir)
    source_dir.mkdir(parents=True)
    patched = source_dir / 'NativeKeyStoreEvents.cpp'
    shutil.copyfile(source, patched)
    log = []
    for patch in PATCHES:
        applied = subprocess.run(
            ['patch', '--batch', '--forward', '-p1', '-i', str(patch)],
            cwd=source_dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        log.append(f'== {patch.name} ==\n' + (applied.stdout or ''))
        if applied.returncode:
            (OUT / 'aks-patch.log').write_text(''.join(log))
            raise SystemExit(f'AppleKeyStoreState patch {patch.name} did not apply:\n' + (applied.stdout or '')[-2500:])
    (OUT / 'aks-patch.log').write_text(''.join(log))
    destination = OUT / 'NativeKeyStoreEvents.o'
    command = compile_command(record, patched, destination, extra=('-I', str(source_dir)))
    (OUT / 'aks-compile-command.json').write_text(json.dumps(command, indent=2) + '\n')
    result = subprocess.run(command, cwd=record['directory'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (OUT / 'aks-compile.log').write_text(result.stdout)
    if result.returncode:
        raise SystemExit(result.stdout[-3500:])
    check_object(destination.read_bytes(), 'NativeKeyStoreEvents')
    return destination


def main():
    if not SOURCE.is_file():
        raise SystemExit(f'{SOURCE} missing')
    record = json.loads(RECIPE.read_text().strip().rstrip(','))
    OUT.mkdir(parents=True, exist_ok=True)
    destination = OUT / 'KeyStoreBoard.o'
    extra = ['-DNX769J_D94AP_RAM_EVENTS=1']
    if state_revision(find_state_source()) == '2051df32':
        extra.append('-DNX769J_AKS_CATALOG_HOOKS=1')
    command = compile_command(record, SOURCE, destination, extra=extra)
    (OUT / 'compile-command.json').write_text(json.dumps(command, indent=2) + '\n')
    result = subprocess.run(command, cwd=record['directory'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (OUT / 'compile.log').write_text(result.stdout)
    if result.returncode:
        raise SystemExit(result.stdout[-3500:])
    check_object(destination.read_bytes(), 'KeyStoreBoard')
    catalog_events = ROOT / 'build/apple-key-store-state/NativeKeyStoreEvents.o'
    if not catalog_events.is_file():
        raise SystemExit(f'{catalog_events} missing; build AppleKeyStoreState first')
    events = state_object(record, catalog_events)
    late = OUT / 'NativeKeyStoreEvents.late.o'
    editor = ROOT / 'scripts/macho-object-edit.py'
    subprocess.run([
        sys.executable, str(editor), '--empty-section=__DATA,__mod_init_func',
        '--globalize-symbol=__GLOBAL__sub_I_NativeKeyStoreEvents.cpp',
        str(events), str(late)
    ], check=True)
    # Replace the one-member catalog archive with the edited member. Keeping
    # the late constructor in both archives causes duplicate metaclass symbols
    # when the resident defconfig force-loads the AppleKeyStoreState archive.
    state_archive = ROOT / 'build/apple-key-store-state/libAppleKeyStoreState.a'
    state_archive.unlink(missing_ok=True)
    subprocess.run(['xcrun', 'ar', 'rcs', state_archive, late], check=True)
    archive = OUT / 'libNX769JKeyStore.a'
    archive.unlink(missing_ok=True)
    subprocess.run(['xcrun', 'ar', 'rcs', archive, destination], check=True)
    print(f'KeyStoreBoard: -Werror build and {TRIPLE} object audit passed')


if __name__ == '__main__':
    main()
