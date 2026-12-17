"""Exercise the board's direct Data header with a mock disk and a real seed if supplied."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class OwnerDiskTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('c++'), 'C++17 compiler required')
    def test_reopen_boundaries_and_short_io(self):
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'owner-disk'
            command = ['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2',
                       str(ROOT / 'package/tests/Nx769jOwnerDisk.cpp'), '-o', str(exe)]
            subprocess.run(command, check=True)
            nxsb = os.environ.get('NX769J_NXSB')
            subprocess.run([str(exe)] + ([nxsb] if nxsb else []), check=True, timeout=20)

    def test_direct_window_precedes_publication(self):
        import runpy
        source = os.environ.get('RAM_BLOCK_SOURCE')
        if not source:
            self.skipTest('Set RAM_BLOCK_SOURCE to the selected RamBlock checkout')
        stage = runpy.run_path(str(ROOT / 'scripts/build-nx769j-sheng-ufs.py'))['stage_ram']
        with tempfile.TemporaryDirectory() as temp:
            text = stage(Path(source), Path(temp)).read_text()
        self.assertLess(text.index('!nx_owner_open('), text.index('registerService();'))
        self.assertIn('ownerFailed = true', text)
        self.assertIn('online && !ownerFailed', text)
        self.assertNotIn('native_ufs_store_open', text)
        self.assertIn('if (ownerStage)', text)
        self.assertIn('else {\n      actual=ramSparseIO(', text)


if __name__ == '__main__':
    unittest.main()
