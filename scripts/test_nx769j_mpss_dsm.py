# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Replay SCM descriptor publication, VMID transfer and rollback in host RAM."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'package'


class MpssDsmTests(unittest.TestCase):
    def test_dsm(self):
        cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
        cxx = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
        if not cc or not cxx:
            self.skipTest('C11 and C++17 compilers required')
        body = (PACKAGE / 'storage/Nx769jMpssDsm.h').read_text(encoding='utf8')
        enabled = '#if defined(KERNEL) && (defined(__aarch64__) || defined(__arm64__))'
        self.assertEqual(body.count(enabled), 1)
        body = body.replace(enabled, '#if 1')
        body, bindings = re.subn(r'\b(x[0-7]) asm\("\1"\)', r'\1', body)
        self.assertEqual(bindings, 8)
        body = body.replace('register uint64_t', 'uint64_t')
        body, calls = re.subn(r'__asm__ volatile\("smc #0"[^;]*\);',
                              'simulate(x0,x1,x2,x3,x4,x5,x6,x7);', body)
        self.assertEqual(calls, 1)
        body = body.replace('__asm__ volatile("dsb sy" ::: "memory");',
                            '__atomic_thread_fence(__ATOMIC_SEQ_CST);')
        self.assertNotRegex(re.sub(r'//.*', '', body), r'\b(?:asm|__asm__|smc)\b')
        out = ROOT / 'out/r36-dsm'
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            work = Path(tmp)
            env = dict(os.environ, TMPDIR=tmp, TMP=tmp, TEMP=tmp)
            (work / 'Dsm.inc').write_text(body, encoding='utf8')
            flags = ['-O1', '-g', '-Wall', '-Wextra', '-Werror', '-I', PACKAGE / 'baseband/include']
            obj = work / 'baseband.o'
            subprocess.run([cc, '-std=gnu11', *flags, '-c', PACKAGE / 'baseband/Nx769jBaseband.c',
                            '-o', obj], env=env, cwd=tmp, check=True, timeout=30)
            exe = work / 'dsm.exe'
            subprocess.run([cxx, '-std=c++17', *flags, '-I', work, '-I', PACKAGE / 'storage',
                            PACKAGE / 'tests/Nx769jMpssDsm.cpp', obj, '-o', exe],
                           env=env, cwd=tmp, check=True, timeout=30)
            output = subprocess.check_output([exe], env=env, cwd=tmp, text=True, timeout=10)
            self.assertIn('PASS: DSM/QLink SCM, 43 cases', output)
            print(output.strip())


if __name__ == '__main__':
    unittest.main()
