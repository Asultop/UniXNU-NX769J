"""Offline NX769J PCIe0 power, ITS and DMA checks. No hardware access."""
from nx769j_soc import soc_root
import importlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

inputs = importlib.import_module((__package__ + '.' if __package__ else '') + 'prepare-nx769j-wifi-inputs')
root = Path(__file__).resolve().parents[1]


class WifiPlatformTests(unittest.TestCase):
    def test_platform(self):
        cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
        cxx = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
        if not cc or not cxx:
            self.skipTest('requires C and C++17 compilers')
        dtb = Path(os.environ.get('NX769J_HANDOFF_DTB', root / '.cache/firmware/android-handoff.dtb'))
        self.assertTrue(dtb.is_file(), 'Set NX769J_HANDOFF_DTB to the live Android or ABL tree with applied overlays')
        header = inputs.build(dtb)[1]
        flags = ['-Wall', '-Wextra', '-Werror', '-O2']
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / 'Nx769jWifiProfile.inc').write_text(header, encoding='utf8')
            soc = soc_root(root) / 'kits/Sm8650Platform'
            obj, exe = work / 'smmu.o', work / 'platform.exe'
            subprocess.run([cc, '-std=c11', *flags, '-c', soc / 'Sm8650AppsSmmu.c',
                            '-o', obj], check=True)
            subprocess.run([cxx, '-std=c++17', *flags, '-I', work, '-I', soc,
                            '-I', root / 'drivers/Ath12kWifi/include',
                            root / 'package/tests/WifiPlatform.cpp', obj, '-o', exe], check=True)
            subprocess.run([exe], check=True)


if __name__ == '__main__':
    unittest.main()
