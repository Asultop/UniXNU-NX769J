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
        base = Path(__file__).resolve().parents[1] / 'package/gpu/observer'
        for src in (base / 'Test.cpp', base / 'tests/GmuOwnership.cpp'):
            with self.subTest(src=src.name), tempfile.TemporaryDirectory() as work:
                binary = Path(work) / 'gates.exe'
                subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', str(src), '-o', str(binary)], check=True)
                subprocess.run([binary], check=True, timeout=5)

    def test_console(self):
        probe = ObserverText()
        data = (b'NX769J GPU ARC match=1 reads=1091 cx=10 mx=10 gfx=15\n'
                b'NX769J GPU GMU tcm=0 words=119,10,6 dst=1b400,1d3e6,1d3f7 written=0\n'
                b'NX769J GPU GMU clean=1 line=64 held=1 mapped=0\n'
                b'NX769J GPU GMU released private=1 mapped=0\n'
                b'NX769J GPU gates stage=1 valid=0x7 window=0 off=0x4 observed=0x0 error=0\n'
                b'NX769J GPU clocks cfg=0 memnoc=0 dvm=0 cx=0 hw=0 ahb=0 smmu=0 gmu=0\n'
                b'NX769J GPU CX deferred supply or thermal state\n'
                b'NX769J GPU CX status=0 writes=3 wait_us=3 off=7000 value=1 mask=1f7f cx=f822f800 hw=a800010a ahb=0 vote=1\n'
                b'NX769J GPU GR0 scr0=2f0406 id=4c017e18,40000016,5511 gfsr=0\n'
                b'NX769J GPU SMMU scan=0 reads=140 last=35000 valid=0 nonfault=0 sid5=0 active=0 slot=0 cb=2 mapped=0\n')
        for i in range(0, len(data), 5):
            probe.console(data[i:i+5])
        self.assertEqual(list(probe.progress.events.values()), data.decode().splitlines())
