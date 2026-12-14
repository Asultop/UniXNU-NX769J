#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check the NX769J GMU cache callback sequence entirely on the host."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class GmuCacheTests(unittest.TestCase):
    def test_clean_image(self):
        cxx = os.environ.get('CXX') or shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            self.skipTest('C++ compiler required')
        source = Path(__file__).resolve().parents[1] / 'package/gpu/observer/tests/GmuCache.cpp'
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / 'gmu-cache.exe'
            subprocess.run([cxx, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-fno-exceptions',
                            '-fno-rtti', str(source), '-o', str(binary)], check=True, timeout=60)
            subprocess.run([binary], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
