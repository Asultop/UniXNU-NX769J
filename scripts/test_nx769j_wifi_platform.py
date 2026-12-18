"""Offline NX769J PCIe0 power, ITS and DMA checks. No hardware access."""
import importlib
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
        captures = (root / 'out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb',
                    root / 'out/menu-hardware-20261211-175320/android-abl.dtb')
        headers = [inputs.build(p)[1] for p in captures if p.is_file()]
        if not headers:
            self.skipTest('requires an NX769J Android or ABL tree')
        self.assertEqual(len(set(headers)), 1)
        flags = ['-Wall', '-Wextra', '-Werror', '-O2']
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / 'Nx769jWifiProfile.inc').write_text(headers[0], encoding='utf8')
            soc = root / 'drivers/Unixnu-sm8650-common/kits/Sm8650Platform'
            obj, exe = work / 'smmu.o', work / 'platform.exe'
            subprocess.run([cc, '-std=c11', *flags, '-c', soc / 'Sm8650AppsSmmu.c',
                            '-o', obj], check=True)
            subprocess.run([cxx, '-std=c++17', *flags, '-I', work,
                            '-I', root / 'drivers/Ath12kWifi/include',
                            root / 'package/tests/WifiPlatform.cpp', obj, '-o', exe], check=True)
            subprocess.run([exe], check=True)


if __name__ == '__main__':
    unittest.main()
