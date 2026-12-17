# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Run the NX769J PMIC GLINK protocol tests on the host."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class BattmgrTests(unittest.TestCase):
    def test_protocol(self):
        cxx = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            self.skipTest('C++ compiler required')
        source = Path(__file__).resolve().parents[1] / 'package/battery/adsp/tests/Battmgr.cpp'
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / 'battmgr.exe'
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-fno-exceptions',
                            '-fno-rtti', str(source), '-o', str(binary)], check=True)
            subprocess.run([binary], check=True, timeout=5)

    def test_battery_interface(self):
        cc = shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
        if not cc:
            self.skipTest('C compiler required')
        source = Path(__file__).resolve().parents[1] / 'package/battery/tests/BatteryInterface.c'
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / 'battery-interface.exe'
            subprocess.run([cc, '-std=c11', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(binary)],
                           check=True)
            subprocess.run([binary], check=True, timeout=5)


if __name__ == '__main__':
    unittest.main()
