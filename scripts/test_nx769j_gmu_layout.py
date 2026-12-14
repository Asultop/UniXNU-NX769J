#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Offline NX769J A750 layout and HWSCHED tests. Never fetch or stage firmware."""
import hashlib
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


SOURCE = gpu.ROOT / 'package/gpu/observer/tests/GmuLayout.cpp'
GMU = gpu.ROOT / '.cache/gpu-firmware/gmu_gen70900.bin'
CXX = os.environ.get('CXX') or shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')


class GmuLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not CXX:
            raise unittest.SkipTest('C++ compiler required')
        work = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.binary = Path(work) / 'gmu-layout.exe'
        subprocess.run([CXX, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-fno-exceptions',
                        '-fno-rtti', str(SOURCE), '-o', str(cls.binary)], check=True, timeout=60)

    def test_malformed(self):
        subprocess.run([self.binary], check=True, timeout=10)

    def test_invalid_input(self):
        with tempfile.TemporaryDirectory() as work:
            image = Path(work) / GMU.name
            for size in (78587, 78588, 78589):
                image.write_bytes(bytes(size))
                with self.assertRaisesRegex(ValueError, 'GMU size or digest'):
                    gpu.read_shared_gmu(image)

    def test_local_gmu(self):
        if not GMU.exists():
            self.skipTest(f'local firmware unavailable at {GMU}')
        self.assertTrue(GMU.is_file() and not GMU.is_symlink())
        self.assertEqual(GMU.stat().st_size, 78588)
        digest = hashlib.sha256(gpu.read_shared_gmu(GMU)).hexdigest()
        for release in ('stock', 'reference'):
            pin = gpu.load_manifest(gpu.MANIFESTS[release])['files'][GMU.name]
            self.assertEqual((pin['bytes'], pin['sha256']), (78588, digest), release)
        subprocess.run([self.binary, GMU], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
