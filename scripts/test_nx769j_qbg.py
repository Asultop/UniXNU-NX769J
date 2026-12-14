"""Exercise the bounded PM8550B reader without a handset."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from nx769j_cdc_boot import ObserverText


class QbgTests(unittest.TestCase):
    def test_paired_registers(self):
        cxx = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            self.skipTest('C++ compiler required')
        source = Path(__file__).resolve().parents[1] / 'package/keys/tests/Qbg.cpp'
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'qbg.exe'
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(exe)],
                           check=True, timeout=30)
            subprocess.run([exe], check=True, timeout=5)

    def test_gauge_data_does_not_affect_bcl(self):
        stream = ObserverText()
        rows = [f'NX769J QBG n={n} apid=600 ocv=4e20,ffff pon_mv=3892,-1 ibat_raw=ff00' for n in range(1, 9)]
        rows.append('NX769J QBG unavailable apid=600 status=3')
        raw = ''.join(f'[   39.110010]: {s}\r\n{s}\n' for s in rows).encode()
        for i in range(0, len(raw), 19):
            stream.console(raw[i:i+19])
        self.assertEqual(list(stream.progress.events.values()), rows)
        self.assertIsNone(stream.progress.supply_min)
        self.assertIsNone(stream.progress.supply_low)
        self.assertIsNone(stream.progress.supply_trip)
