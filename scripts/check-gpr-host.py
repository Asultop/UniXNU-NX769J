#!/usr/bin/env python3
"""Host tests of the GPR packet codec and the audio framework readiness query.

Translated from UniXNU-sheng@639d6a008625ea9c47c5f1f59cc43bbc1641c5fb:
scripts/check-gpr-host.py against package/tests/gpr_host.c and package/ShengGpr.c.
Model tests only.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'package'


def compiler():
    for name in ('cc', 'gcc', 'clang'):
        if shutil.which(name):
            return name
    return None


def main():
    cc = compiler()
    if not cc:
        print('No C compiler found')
        return 1
    sources = [str(PACKAGE / 'tests/gpr_host.c'), str(PACKAGE / 'ShengGpr.c')]
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / 'gpr-host'
        flags = [cc, '-std=c11', '-Wall', '-Wextra', '-Werror', '-O1', '-g']
        if os.name != 'nt' and shutil.which('clang') or os.environ.get('GPR_HOST_SANITIZE') == '1':
            flags += ['-fsanitize=address,undefined']
        done = subprocess.run(flags + sources + ['-o', str(exe)], capture_output=True, text=True)
        if done.returncode and '-fsanitize=address,undefined' in flags:
            # MinGW and older hosts may not ship the sanitizer runtime.
            flags = [f for f in flags if not f.startswith('-fsanitize=')]
            done = subprocess.run(flags + sources + ['-o', str(exe)], capture_output=True, text=True)
        if done.returncode:
            sys.stderr.write(done.stdout + done.stderr)
            return 1
        result = subprocess.run([str(exe)], capture_output=True, text=True)
    sys.stderr.write(result.stderr)
    print(result.stdout.strip())
    return 0 if result.returncode == 0 and result.stdout.startswith('PASS') else 1


if __name__ == '__main__':
    sys.exit(main())
