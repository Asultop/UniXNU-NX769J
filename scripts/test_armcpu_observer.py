"""Check D94AP OPP sampling and bounded performance requests with a host harness and CDC parser."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from nx769j_cdc_boot import ObserverText


class ObserverTests(unittest.TestCase):
    def test_opp_read_only_after_smp(self):
        cxx = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            self.skipTest('C++ compiler required')
        source = Path(__file__).resolve().parents[1] / 'package/cpu/tests/ObserverEpss.cpp'
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / 'opp.exe'
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(binary)], check=True)
            self.assertEqual(subprocess.check_output([binary, 'off'], timeout=5), b'')
            failed = subprocess.check_output([binary, 'no-tm'], timeout=5)
            self.assertIn(b'THERM n=1 deciC=-401,-401,-401,-401 gpu=-401 retry=0', failed)
            self.assertNotIn(b'OPP n=', failed)
            controlled = subprocess.check_output([binary, 'control'], timeout=5)
            self.assertIn(b'DVFS stop d=2 reason=external-request', controlled)
            guarded = subprocess.check_output([binary, 'bcl'], timeout=5)
            self.assertIn(b'BCL sid=1 state=no-adc', guarded)
            self.assertIn(b'BCL trip sid=7 levels=2', guarded)
            self.assertIn(b'BCL low sid=7 mv=3238 samples=4', guarded)
            self.assertNotIn(b'BCL trip sid=1', guarded)
            raw = subprocess.check_output([binary], timeout=5)
        self.assertLess(raw.index(b'THERM n=1 '), raw.index(b'OPP mapped'))
        self.assertNotIn(b'OPP n=1 ', raw)
        for d, expected in enumerate((0, 50, 60, 30)):
            self.assertIn(f'OPP n=3 d={d} khz={960000 + 19200 * d} busy={expected} '.encode(), raw)
        self.assertIn(b'THERM n=1 deciC=428,428,428,428 gpu=-401 retry=2', raw)
        self.assertIn(b'OPP n=4 d=0 unavailable enable=0x0', raw)
        self.assertIn(b'OPP n=4 d=1 unavailable enable=0xffffffff', raw)
        self.assertIn(b'busy=30 slots=3 req=2,1,-1', raw)
        probe = ObserverText()
        for pos in range(0, len(raw), 7):
            probe.console(raw[pos:pos + 7])
        events = list(probe.progress.events.values())
        self.assertEqual(sum(row.startswith('NX769J LUT d=') for row in events), 4)
        self.assertEqual(sum(row.startswith('NX769J OPP n=2 ') for row in events), 4)
        self.assertEqual(sum(row.startswith('NX769J THERM n=1 ') for row in events), 1)
        self.assertFalse(any(' n=3 ' in row for row in events))
        self.assertIsNone(probe.failure)
