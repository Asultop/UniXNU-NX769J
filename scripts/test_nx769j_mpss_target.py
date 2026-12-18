# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compile the production MPSS target with simulated registers and process-local RAM."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'package'


class MpssTargetTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('NX769J_FIRMWARE'), 'local NX769J modem.img fixtures')
    def test_target(self):
        folder = Path(os.environ['NX769J_FIRMWARE']).resolve()
        if os.name == 'nt':
            def linux(path):
                return subprocess.check_output(['wsl.exe', '-e', 'wslpath', '-u', str(path)],
                                               text=True, timeout=30).strip()
            subprocess.run(['wsl.exe', '-e', 'env', 'NX769J_FIRMWARE=' + linux(folder),
                            'python3', '-B', linux(Path(__file__).resolve())], check=True, timeout=180)
            return
        body = (PACKAGE / 'storage/Nx769jMpssTarget.h').read_text(encoding='utf8')
        # Keep the production register initialization, retry loop and every
        # volatile store. Replace only register binding and the two asm sites.
        body, bindings = re.subn(r'\b(x[0-7]) asm\("\1"\)', r'\1', body)
        self.assertEqual(bindings, 8)
        self.assertEqual(body.count('register uint64_t'), 3)
        body = body.replace('register uint64_t', 'uint64_t')
        body, smcs = re.subn(r'__asm__ volatile\("smc #0"[^;]*\);',
                             'simulate(x0,x1,x2,x3,x4,x5,x6,x7);', body)
        self.assertEqual(smcs, 1)
        barrier = '__asm__ volatile("dsb sy" ::: "memory");'
        self.assertEqual(body.count(barrier), 1)
        body = body.replace(barrier, 'hostBarrier();')
        self.assertNotRegex(body, r'\b(?:asm|__asm__|smc)\b')
        out = ROOT / 'out/r34-mpss'
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            work = Path(tmp)
            env = dict(os.environ, TMPDIR=tmp)
            (work / 'Target.inc').write_text(body, encoding='utf8')
            flags = ['-O2', '-Wall', '-Wextra', '-Werror', '-I', PACKAGE / 'baseband/include']
            objects = []
            for source in ('battery/adsp/FatVolume.c', 'baseband/Nx769jBaseband.c'):
                obj = work / (Path(source).stem + '.o')
                subprocess.run(['cc', '-std=c11', *flags, '-c', PACKAGE / source, '-o', obj],
                               env=env, check=True, timeout=30)
                objects.append(obj)
            exe = work / 'target'
            subprocess.run(['c++', '-std=c++17', *flags, '-I', work, '-I', PACKAGE / 'storage',
                            PACKAGE / 'tests/Nx769jMpssTarget.cpp', *objects, '-lcrypto', '-o', exe],
                           env=env, check=True, timeout=30)
            rows = subprocess.check_output([exe, folder / 'Official/9008/modem.img',
                                            folder / 'HyperOS4/Firmware/Firmware/modem.img'],
                                           text=True, timeout=120).splitlines()
            summary = [row for row in rows if row.startswith('target ')]
            self.assertEqual(summary, [
                'target 1 cases 21 calls 15 mappings 48 readback 235101868',
                'target 2 cases 21 calls 15 mappings 48 readback 235409068'])
            print(*summary, sep='\n')


if __name__ == '__main__':
    unittest.main()
