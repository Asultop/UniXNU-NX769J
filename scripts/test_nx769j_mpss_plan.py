# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Replay MPSS transfer plans and PAS session lifecycles on both local releases."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MpssPlanTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('NX769J_FIRMWARE'), 'local NX769J modem.img fixtures')
    def test_plan(self):
        folder = Path(os.environ['NX769J_FIRMWARE']).resolve()
        if os.name == 'nt':
            def linux(path):
                return subprocess.check_output(['wsl.exe', '-e', 'wslpath', '-u', str(path)],
                                               text=True, timeout=30).strip()
            subprocess.run(['wsl.exe', '-e', 'env', 'NX769J_FIRMWARE=' + linux(folder),
                            'python3', '-B', linux(Path(__file__).resolve())], check=True, timeout=180)
            return
        out = ROOT / 'out/r34-mpss'
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            env = dict(os.environ, TMPDIR=tmp)
            flags = ['-O2', '-Wall', '-Wextra', '-Werror', '-I', ROOT / 'package/baseband/include']
            objects = []
            for source in ('battery/adsp/FatVolume.c', 'baseband/Nx769jBaseband.c'):
                obj = Path(tmp) / (Path(source).stem + '.o')
                subprocess.run(['cc', '-std=c11', *flags, '-c', ROOT / 'package' / source, '-o', obj],
                               env=env, check=True, timeout=30)
                objects.append(obj)
            exe = Path(tmp) / 'plan'
            subprocess.run(['c++', '-std=c++17', *flags, ROOT / 'package/tests/Nx769jMpssPlan.cpp',
                            *objects, '-lcrypto', '-o', exe], env=env, check=True, timeout=30)
            rows = subprocess.check_output([exe, folder / 'Official/9008/modem.img',
                                            folder / 'HyperOS4/Firmware/Firmware/modem.img'],
                                           text=True, timeout=120).splitlines()
            self.assertEqual(rows, ['family 1 DTB 1/4000 MPSS 45/e200000',
                                    'PAS 1 cases 78 spans 46 bytes 235085484',
                                    'family 2 DTB 1/4000 MPSS 45/e200000',
                                    'PAS 2 cases 78 spans 46 bytes 235392684', 'rejected 116'])
            print(*rows, sep='\n')


if __name__ == '__main__':
    unittest.main()
