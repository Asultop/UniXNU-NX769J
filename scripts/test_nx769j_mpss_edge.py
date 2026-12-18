# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Exercise the owned MPSS transport on host-only SMEM and IPCC arrays."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'package/baseband'


class MpssEdgeTests(unittest.TestCase):
    def test_edge(self):
        cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
        cxx = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
        if not cc or not cxx:
            self.skipTest('C11 and C++17 compilers required')
        out = ROOT / 'out/r35-edge'
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            env = dict(os.environ, TMPDIR=tmp, TMP=tmp, TEMP=tmp)
            flags = ['-O1', '-g', '-Wall', '-Wextra', '-Werror', '-pthread', '-I', BASE / 'include']
            objects = []
            for stem in ('Nx769jBaseband', 'Nx769jMpssLink', 'redwood_qmi', 'redwood_qrtr'):
                obj = Path(tmp) / (stem + '.o')
                subprocess.run([cc, '-std=gnu11', *flags, '-c', BASE / (stem + '.c'), '-o', obj],
                               env=env, cwd=tmp, check=True, timeout=30)
                objects.append(obj)
            exe = Path(tmp) / 'edge.exe'
            subprocess.run([cxx, '-std=c++17', *flags, ROOT / 'package/tests/Nx769jMpssEdge.cpp',
                            *objects, '-o', exe], env=env, cwd=tmp, check=True, timeout=30)
            output = subprocess.check_output([exe], cwd=tmp, env=env, text=True, timeout=10)
            self.assertIn('PASS: MPSS edge 43 cases', output)
            print(output.strip())


if __name__ == '__main__':
    unittest.main()
