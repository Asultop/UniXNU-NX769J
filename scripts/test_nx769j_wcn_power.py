"""Exercise the WCN lease manager without accessing hardware."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

if __package__:
    from . import nx769j_stock_fdt, nx769j_wifi
else:
    import nx769j_stock_fdt
    import nx769j_wifi

ROOT = Path(__file__).resolve().parents[1]


class WcnPowerTests(unittest.TestCase):
    def test_ownership(self):
        package = ROOT / 'package'
        flags = ['-Wall', '-Wextra', '-Werror']
        with tempfile.TemporaryDirectory() as tmp:
            obj = Path(tmp) / 'QcomRpmh.o'
            exe = Path(tmp) / 'wcn.exe'
            subprocess.run([os.getenv('CC', 'gcc'), '-std=c11', *flags, '-c',
                            package / 'QcomRpmh.c', '-o', obj], check=True)
            subprocess.run([os.getenv('CXX', 'c++'), '-std=c++17', '-pthread', *flags,
                            package / 'Nx769jWcnPower.cpp', package / 'tests/Nx769jWcnPower.cpp',
                            obj, '-o', exe], check=True)
            subprocess.run([exe], check=True, timeout=30)
            subprocess.run([exe, 'bt-only'], check=True, timeout=30)

    def test_stock_routes(self):
        paths = [ROOT / 'out/android-facts-20261217/nx769j-facts/vendor-fdt.dtb',
                 ROOT / 'out/menu-hardware-20261211-175320/android-abl.dtb']
        if not any(path.is_file() for path in paths):
            self.skipTest('No saved NX769J trees')
        for path in paths:
            if path.is_file():
                with self.subTest(tree=path.name):
                    nx769j_wifi.check_radio(nx769j_stock_fdt.tree(path.read_bytes()))
        self.assertEqual([bool(bt) for _, _, _, bt in nx769j_wifi.RAILS], [True]*6 + [False]*2)


if __name__ == '__main__':
    unittest.main()
