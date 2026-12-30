#!/usr/bin/env python3
"""Host regression for loader-owned DRAM donation and runtime ADT exclusion slots."""
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]

class MemoryPlanTests(unittest.TestCase):
    def test_remote_exclusions(self):
        cc=shutil.which('gcc') or shutil.which('clang')
        if not cc:self.skipTest('C compiler required')
        with tempfile.TemporaryDirectory() as tmp:
            exe=Path(tmp)/'remote'
            subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-I',ROOT/'firmware/xnup',
                            ROOT/'package/tests/Nx769jRemoteMap.c','-o',exe],check=True)
            subprocess.run([exe],check=True)

    def test_ownership_complement_and_adt_readback(self):
        cc=shutil.which('gcc') or shutil.which('clang')
        if not cc:self.skipTest('C compiler required')
        template=runpy.run_path(str(ROOT/'scripts/test_nx769j_adt.py'))['fixture']()
        with tempfile.TemporaryDirectory() as name:
            work=Path(name);exe=work/'memory.exe';tree=work/'template.adt';tree.write_bytes(template)
            subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-I',str(ROOT/'firmware/xnup'),
                str(ROOT/'package/tests/Nx769jMemoryPlan.c'),'-o',str(exe)],check=True)
            result=subprocess.run([str(exe),str(tree)],capture_output=True,check=True)
            self.assertIn(b'255 exhaustive ownership patterns',result.stdout)
            print(result.stdout.decode().strip())
            actual=Path('D:/Unixnu-build/out/r110-adt/reviewed-template.adt')
            if actual.is_file():subprocess.run([str(exe),str(actual)],check=True)
if __name__=='__main__':unittest.main()
