#!/usr/bin/env python3
"""Only the D94AP fileset needs the shared RELEASE layout reference."""
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile


def stable_platform_archive(tree):
    """Remove variable Apple ar index padding from the RELEASE cache key."""
    directory = tree / 'build/armdt-platform'
    obj = directory / 'ArmDTPlatform.o'
    archive = directory / 'libArmDTPlatform.a'
    data = obj.read_bytes()
    nm = ['llvm-nm'] if shutil.which('llvm-nm') else ['xcrun', 'nm']

    def inspect(path):
        members = subprocess.check_output(['llvm-ar', 't', path]).splitlines()
        if members != [obj.name.encode()] or subprocess.check_output(['llvm-ar', 'p', path, obj.name]) != data:
            raise ValueError('Expected exactly the audited ArmDTPlatform.o in ' + str(path))
        output = subprocess.check_output([*nm, '-gU', '-j', path], text=True)
        return sorted({line for line in output.splitlines() if line})

    exports = inspect(archive)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        candidate = Path(tmp) / archive.name
        subprocess.run(['llvm-ar', '--format=darwin', 'rcsD', candidate, obj], check=True)
        if not exports or inspect(candidate) != exports:
            raise ValueError('Changed ArmDTPlatform exports')
        if archive.read_bytes() != candidate.read_bytes():
            candidate.replace(archive)


if __name__ == '__main__':
    # A resident-kernel iteration may already have a verified same-profile
    # RELEASE layout reference.  Allow the caller to reuse that immutable
    # artifact instead of rebuilding the comparison kernel on Linux.
    if os.environ.get('XNU_REUSE_FILESET_REFERENCE') == '1':
        reference = Path.cwd() / 'build/xnu/fileset-reference/mach.release.bcm2837.unstripped.noctf'
        if reference.is_file():
            print(f'Reusing fileset reference: {reference}')
            raise SystemExit(0)
    if os.environ['XNU_KERNEL_CHAINED_FIXUPS'] == '1':
        stable_platform_archive(Path.cwd())
        reference = Path(__file__).with_name('build-fileset-release-reference.py')
        command = [sys.executable, reference, '--tree', '.']
        # The Linux ld64 build lacks Apple's LTO plugin. A non-LTO RELEASE image has the same exported
        # layout contract that prelink consumes, while the actual device kernel remains BUILD_LTO=0.
        if platform.system() == 'Darwin':
            command.append('--lto')
        else:
            print('Linux ld64: building the RELEASE layout reference without LTO')
        subprocess.run(command, check=True)
    else:
        print('Standalone kernel uses threaded starts. No fileset reference required.')
