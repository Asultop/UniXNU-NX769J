"""The normal CDC console hands over only for the exact EDL request line."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('cc') or shutil.which('gcc'), 'C compiler required for the matcher fixture')
class EdlRequestTest(unittest.TestCase):
    def test_exact_request_line_only(self):
        compiler = shutil.which('cc') or shutil.which('gcc')
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / 'fixture.exe'
            subprocess.run([compiler, '-O2', '-std=c11', '-Wall', '-Wextra', '-Werror',
                            '-I', str(ROOT/'package/usb'),
                            str(ROOT/'package/tests/Nx769jEdlRequestFixture.c'), '-o', str(exe)], check=True)
            out = subprocess.check_output([str(exe)]).decode()
        self.assertIn('ignores everything else', out)

    def test_dload_clear_and_cookie_rollback(self):
        compiler = shutil.which('cc') or shutil.which('gcc')
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / 'edl.exe'
            subprocess.run([compiler, '-O2', '-std=c11', '-Wall', '-Wextra', '-Werror',
                            '-I', str(ROOT/'package/usb'), str(ROOT/'package/tests/Nx769jEdl.c'),
                            str(ROOT/'package/usb/Nx769jEdl.c'), '-o', str(exe)], check=True)
            out = subprocess.check_output([str(exe)]).decode()
        self.assertIn('dload clear', out)


if __name__ == '__main__':
    unittest.main()
