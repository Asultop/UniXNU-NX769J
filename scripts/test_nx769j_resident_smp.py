#!/usr/bin/env python3
"""Check seven-core Resident evidence with the nonzero boot logical CPU."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
class ResidentSmpTests(unittest.TestCase):
    def test_cpu0_admission_and_progress_loss(self):
        compiler=shutil.which('g++') or shutil.which('clang++')
        if not compiler:self.skipTest('C++ compiler required')
        with tempfile.TemporaryDirectory() as folder:
            exe=Path(folder)/'smp.exe'
            subprocess.run([compiler,'-std=c++11','-Wall','-Wextra','-Werror',
                str(ROOT/'package/tests/ResidentSmp.cpp'),'-o',str(exe)],check=True)
            subprocess.run([str(exe)],check=True)
if __name__=='__main__':unittest.main()
