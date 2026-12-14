# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Replay the NX769J split-MDT copy/zero geometry using local firmware read only."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def fixtures():
    root = os.environ.get('NX769J_FIRMWARE')
    if not root:
        raise unittest.SkipTest('set NX769J_FIRMWARE to use the local firmware fixtures')
    return [Path(root) / subdir / 'modem.img' for subdir in ('Official/9008', 'HyperOS4/Firmware/Firmware')]


def check_suite():
    compiler = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
    if not compiler:
        raise unittest.SkipTest('C++ compiler required')
    images = fixtures()
    if not all(image.is_file() for image in images):
        raise unittest.SkipTest('both local NX769J modem.img fixtures required')
    source = ROOT / 'package/battery/adsp/tests/Nx769jAdspPlan.cpp'
    with tempfile.TemporaryDirectory() as directory:
        binary = Path(directory) / 'nx769j_adsp_plan.exe'
        subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        '-fno-exceptions', '-fno-rtti', str(source), '-o', str(binary)],
                       cwd=ROOT, check=True)
        prefixes = []
        from pyfatfs.PyFatFS import PyFatFS
        for image in images:
            pair = []
            with PyFatFS(str(image), read_only=True) as volume:
                for stem, length in (('adsp', 1876), ('adsp_dtb', 148)):
                    prefix = volume.readbytes('/image/' + stem + '.mdt')[:length]
                    if len(prefix) != length or prefix != volume.readbytes('/image/' + stem + '.b00'):
                        raise AssertionError(f'{image}: inconsistent {stem} prefix')
                    pair.append(prefix)
            prefixes.append(pair)
        with tempfile.TemporaryDirectory() as fixture_directory:
            files = []
            for family, pair in enumerate(prefixes):
                for name, prefix in zip(('adsp', 'adsp_dtb'), pair):
                    path = Path(fixture_directory) / f'{family}-{name}.b00'
                    path.write_bytes(prefix)
                    files.append(str(path))
            result = subprocess.run([str(binary), *files], cwd=ROOT, check=True,
                                    capture_output=True, text=True, timeout=10)
            return result.stdout.strip()


class AdspPlanTests(unittest.TestCase):
    def test_real_read_only_firmware_replay(self):
        self.assertEqual(check_suite(), 'nx769j adsp plan: ok')


if __name__ == '__main__':
    unittest.main()
