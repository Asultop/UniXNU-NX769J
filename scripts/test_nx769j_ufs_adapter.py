#!/usr/bin/env python3
import shutil,subprocess,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
class UfsAdapterTest(unittest.TestCase):
 def test_read_only_lifecycle(self):
  compiler=shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
  if not compiler:self.skipTest('C++ compiler required')
  with tempfile.TemporaryDirectory() as d:
   exe=Path(d)/'ufs.exe';subprocess.run([compiler,'-std=c++17','-Wall','-Wextra','-Werror','-Wno-missing-field-initializers','-I',str(ROOT/'package/storage'),'-I',str(ROOT/'package/drivers'),str(ROOT/'package/storage/Nx769jUfsAdapter.cpp'),str(ROOT/'package/tests/Nx769jUfsAdapter.cpp'),'-o',str(exe)],check=True);self.assertIn('read-only ownership',subprocess.check_output([str(exe)],text=True))
if __name__=='__main__':unittest.main()
