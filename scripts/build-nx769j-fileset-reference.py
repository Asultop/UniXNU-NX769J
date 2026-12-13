#!/usr/bin/env python3
"""Only the D94AP fileset needs the shared RELEASE layout reference."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def stable_platform_archive(tree):
    """Remove variable Apple ar index padding from the RELEASE cache key."""
    directory = tree / 'build/armdt-platform'
    obj = directory / 'ArmDTPlatform.o'
    archive = directory / 'libArmDTPlatform.a'
    data = obj.read_bytes()

    def inspect(path):
        members = subprocess.check_output(['llvm-ar', 't', path]).splitlines()
        if members != [obj.name.encode()] or subprocess.check_output(['llvm-ar', 'p', path, obj.name]) != data:
            raise ValueError('Expected exactly the audited ArmDTPlatform.o in ' + str(path))
        return subprocess.check_output(['xcrun', 'nm', '-gjU', path]).splitlines()

    exports = inspect(archive)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        candidate = Path(tmp) / archive.name
        subprocess.run(['llvm-ar', '--format=darwin', 'rcsD', candidate, obj], check=True)
        if not exports or inspect(candidate) != exports:
            raise ValueError('Changed ArmDTPlatform exports')
        if archive.read_bytes() != candidate.read_bytes():
            candidate.replace(archive)


if __name__ == '__main__':
    if os.environ['XNU_KERNEL_CHAINED_FIXUPS'] == '1':
        stable_platform_archive(Path.cwd())
        reference = Path(__file__).with_name('build-fileset-release-reference.py')
        subprocess.run([sys.executable, reference, '--tree', '.', '--lto'], check=True)
    else:
        print('Standalone kernel uses threaded starts. No fileset reference required.')
