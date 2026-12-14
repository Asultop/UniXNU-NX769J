#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Replay the A750 disabled-context handoff against a RAM register bank."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

if __package__:
    from . import nx769j_gpu_firmware as gpu
else:
    import nx769j_gpu_firmware as gpu


class GmuHandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cxx = os.environ.get('CXX') or shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            raise unittest.SkipTest('C++ compiler required')
        source = gpu.ROOT / 'package/gpu/observer/tests/GmuHandoff.cpp'
        work = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.binary = Path(work) / 'gmu-handoff.exe'
        subprocess.run([cxx, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-fno-exceptions',
                        '-fno-rtti', str(source), '-o', str(cls.binary)], check=True, timeout=60)

    def test_missing_lease(self):
        subprocess.run([self.binary], check=True, timeout=10)

    def test_disabled_context(self):
        path = os.environ.get('NX769J_GMU_IMAGE')
        image = Path(path) if path else gpu.ROOT / '.cache/gpu-firmware/gmu_gen70900.bin'
        if not path and not image.exists():
            self.skipTest(f'local firmware unavailable at {image}')
        gpu.read_shared_gmu(image)
        subprocess.run([self.binary, image], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
