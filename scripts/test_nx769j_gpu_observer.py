"""Check inherited clock and GR0 reads without an MMIO connection."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from nx769j_cdc_boot import ObserverText


class GpuObserverTests(unittest.TestCase):
    def test_gates(self):
        cxx = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            self.skipTest('C++ compiler required')
        src = Path(__file__).resolve().parents[1] / 'package/gpu/observer/Test.cpp'
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / 'gates.exe'
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', str(src), '-o', str(binary)], check=True)
            subprocess.run([binary], check=True, timeout=5)

    def test_console(self):
        probe = ObserverText()
        data = (b'NX769J GPU ARC match=1 reads=1091 cx=10 mx=10 gfx=15\n'
                b'NX769J GPU gates stage=1 valid=0x7 window=0 off=0x4 observed=0x0 error=0\n'
                b'NX769J GPU clocks cfg=0 memnoc=0 dvm=0 cx=0 hw=0 ahb=0 smmu=0 gmu=0\n')
        for i in range(0, len(data), 5):
            probe.console(data[i:i+5])
        self.assertEqual(list(probe.progress.events.values()), data.decode().splitlines())
