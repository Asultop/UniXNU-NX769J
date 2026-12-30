#!/usr/bin/env python3
"""Host regression for the NX769J resident-loader UFS shared-page contract."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPILER = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')


class LoaderUfsTests(unittest.TestCase):
    @unittest.skipUnless(COMPILER, 'C++17 compiler required')
    def test_ownership_restore_and_write_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / 'loader-ufs.exe'
            subprocess.run([COMPILER, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            '-I', str(ROOT / 'package/storage'),
                            str(ROOT / 'package/tests/Nx769jLoaderUfs.cpp'), '-o', str(exe)],
                           check=True)
            result = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
            self.assertIn('ownership and write-policy tests passed', result.stdout)

    def test_contract_is_nx769j_specific_and_fail_closed(self):
        header = (ROOT / 'package/storage/Nx769jLoaderUfs.h').read_text()
        config = (ROOT / 'scripts/data/nx769j-xnup.toml').read_text()
        self.assertIn('ControllerBase = 0x01d84000ULL', header)
        self.assertIn('write_policy = "unproven-no-write"', config)
        for forbidden in ('0xA7100000', '0xA8000000', '0x10000000', 'HC_PA'):
            self.assertNotIn(forbidden, header)
        self.assertIn('bool writeAllowed(const Request &, const Partition &) const { return false; }', header)
        self.assertIn('listIsUefi(page_.uefiList)', header)
        self.assertIn('page_.poisoned = 1', header)


if __name__ == '__main__':
    unittest.main()
