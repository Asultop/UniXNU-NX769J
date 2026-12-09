#!/usr/bin/env python3
"""Build the pinned SoftwareAES component with the NX769J selector fallback.

The fallback treats selected hardware-key requests as ordinary software AES
using the bytes supplied by the caller. It has no SEP or hardware-key security
and must not be used to protect sensitive data. The source checkout stays
unchanged: the patch applies only to build/software-aes/source.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEVICE = Path(os.environ.get('UNIXNU_DEVICE') or ROOT.parent / 'UniXNU-NX769J')
COMPONENT = ROOT / 'drivers/SoftwareAES'
PATCH = DEVICE / 'patches/drivers/SoftwareAES/hardware-key-selectors.patch'
OUT = ROOT / 'build/software-aes'
SOURCE_DIR = OUT / 'source'
OBJECT = OUT / 'NativeAES.o'
ARCHIVE = OUT / 'libSoftwareAES.a'
RECIPE = ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'


def fail(message: str) -> None:
    raise SystemExit('build-nx769j-software-aes: ' + message)


def compile_command(record: dict, source: Path, destination: Path) -> list[str]:
    """Replay an XNU C++ compile recipe with only its source and output changed."""
    arguments = record.get('arguments')
    original = record.get('file')
    if not isinstance(arguments, list) or not isinstance(original, str):
        fail(f'invalid compile record: {RECIPE}')

    command: list[str] = []
    replaced = False
    index = 0
    while index < len(arguments):
        value = arguments[index]
        if value == original:
            command.append(str(source))
            replaced = True
        elif value == '-o':
            if index + 1 >= len(arguments):
                fail(f'incomplete -o in compile record: {RECIPE}')
            command.extend(['-o', str(destination)])
            index += 1
        elif value.startswith('-o') and len(value) > 2:
            command.append('-o' + str(destination))
        else:
            command.append(value)
        index += 1

    if not replaced:
        fail(f'compile record source {original!r} was not found in its arguments')
    if '-o' not in command and not any(value.startswith('-o') and len(value) > 2 for value in command):
        command.extend(['-o', str(destination)])
    command.extend(['-I', str(SOURCE_DIR), '-I', str(ROOT / '.cache/xnu-work/osfmk')])
    return command


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sources', nargs='*', help='ignored for compatibility with component build entries')
    args = parser.parse_args()
    del args.sources

    source = COMPONENT / 'NativeAES.cpp'
    if not source.is_file():
        fail(f'missing {source}; fetch the pinned SoftwareAES component first')
    if not PATCH.is_file():
        fail(f'missing {PATCH}')
    if not RECIPE.is_file():
        fail(f'missing {RECIPE}; run the XNU kernel compile first')

    OUT.mkdir(parents=True, exist_ok=True)
    if SOURCE_DIR.exists():
        shutil.rmtree(SOURCE_DIR)
    shutil.copytree(COMPONENT, SOURCE_DIR)
    result = subprocess.run(['patch', '--batch', '--forward', '-p1', '-i', str(PATCH)],
                            cwd=SOURCE_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (OUT / 'patch.log').write_text(result.stdout or '')
    if result.returncode:
        fail('the selector patch did not apply to the pinned source:\n' + (result.stdout or '')[-2500:])

    patched_source = SOURCE_DIR / 'NativeAES.cpp'
    record = json.loads(RECIPE.read_text(encoding='utf-8').strip().rstrip(','))
    command = compile_command(record, patched_source, OBJECT)
    (OUT / 'compile-command.json').write_text(json.dumps(command, indent=2) + '\n')
    compiled = subprocess.run(command, cwd=record['directory'], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True)
    (OUT / 'compile.log').write_text(compiled.stdout or '')
    if compiled.returncode:
        fail('NativeAES.cpp did not compile:\n' + (compiled.stdout or '')[-3500:])

    sys.path.insert(0, str(ROOT / 'scripts'))
    from kernel_target import TRIPLE, check_object  # noqa: E402
    check_object(OBJECT.read_bytes(), 'NativeAES')

    tool = subprocess.run(['xcrun', 'ar', 'rcs', str(ARCHIVE), str(OBJECT)],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if tool.returncode:
        fail('xcrun ar failed:\n' + (tool.stdout or '')[-2500:])
    print(f'NX769J SoftwareAES: patched-copy build and {TRIPLE} object audit passed')
    print('WARNING: hardware-key selector fallback is software-only and provides no SEP security')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
