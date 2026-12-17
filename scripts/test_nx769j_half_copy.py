"""Compile and run the NX769J RGhA to BGRA conversion regression."""
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    compiler = shutil.which('clang++') or shutil.which('c++') or shutil.which('g++')
    if not compiler:
        raise SystemExit('test_nx769j_half_copy: C++ compiler is unavailable')
    with tempfile.TemporaryDirectory(prefix='nx769j-half-copy-') as directory:
        binary = Path(directory) / 'nx769j-half-copy'
        subprocess.run([
            compiler, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
            '-I', str(ROOT / 'package/display'),
            str(ROOT / 'package/tests/Nx769jHalfCopy.cpp'), '-o', str(binary),
        ], check=True)
        subprocess.run([str(binary)], check=True)


if __name__ == '__main__':
    main()
