# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Exercise only the simulated active DRV2 TCS1 register space."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MpssTcsTests(unittest.TestCase):
    def test_tcs(self):
        cxx = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
        if not cxx:
            self.skipTest('C++17 compiler required')
        out = ROOT / 'out/r36-dsm'
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            env = dict(os.environ, TMPDIR=tmp, TMP=tmp, TEMP=tmp)
            exe = Path(tmp) / 'tcs.exe'
            subprocess.run([cxx, '-std=c++17', '-O1', '-g', '-Wall', '-Wextra', '-Werror',
                            ROOT / 'package/tests/Nx769jMpssTcs.cpp', '-o', exe],
                           env=env, cwd=tmp, check=True, timeout=30)
            output = subprocess.check_output([exe], env=env, cwd=tmp, text=True, timeout=10)
            self.assertIn('PASS: MPSS active TCS1', output)
            print(output.strip())


if __name__ == '__main__':
    unittest.main()
