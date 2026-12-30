"""Exercise the Resident battery worker without IOKit, a device or firmware."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CAPTURE = os.getenv('NX769J_BATTERY_CAPTURE')


class BatteryWorker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = os.getenv('CXX') or shutil.which('c++')
        if not compiler:
            raise unittest.SkipTest('C++17 compiler required')
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        work = Path(tmp.name)
        cls.exe = work/'worker'
        drivers = ROOT/'package/drivers'
        # Keep the worker, policy and Q6 call site. The host fixture supplies
        # only the platform declarations from the removed system includes.
        source = (drivers/'Nx769jResidentBattery.cpp').read_text()
        body = '\n'.join(line for line in source.splitlines() if not line.startswith('#include <'))
        (work/'BatteryWorker.inc').write_text(body+'\n')
        subprocess.run([compiler, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-I', work, '-I', drivers, ROOT/'package/tests/Nx769jBatteryWorker.cpp',
                        '-o', cls.exe], check=True, timeout=60)

    def exercise(self, rows, mode):
        wire = ''.join(' '.join(map(str, row))+'\n' for row in rows)
        p = subprocess.run([self.exe, str(mode)], input=wire, text=True, capture_output=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = p.stdout.splitlines()
        self.assertTrue(lines[-1].startswith(f'PASS mode={mode} '), p.stdout)
        return [tuple(map(int, re.findall(r'=(\d+)', line))) for line in lines[:-1]]

    def test_initial_delivery(self):
        rows = [(5_000_000*i, 5_000_000*i+500, mv, 0x87, 0xe2, 4, 0x29, 32, 1, 0, 17)
                for i, mv in enumerate((4085, 4085, 4085, 4035, 4035), 1)]
        expected = [(3, 4085, 89, 1, 0, 7, 0), (5, 4035, 89, 1, 0, 7, 0)]
        self.assertEqual(self.exercise(rows, 1), expected)
        retried = [(4, 4085, 89, 1, 0, 7, 0), expected[1]]
        self.assertEqual(self.exercise(rows, 2), retried)  # First start failed.
        self.assertEqual(self.exercise(rows, 6), retried)  # First attach failed.
        self.assertEqual(self.exercise(rows, 3), expected[:1])  # Lost feed during inspection.
        self.assertEqual(self.exercise(rows, 4), expected)  # IOReport registration failed.

    def test_failed_withdrawal(self):
        # A synthetic active phase loses the sensor feed during inspection.
        # A failed terminate must clear charger claims before another poll.
        rows = [(5_000_000*i, 5_000_000*i+500, 4085, 3, 0xe2, 4, 0x29, 32, 1, 0, 17)
                for i in range(1, 4)]
        self.assertEqual(self.exercise(rows, 5), [(3, 4085, 89, 1, 1, 3, 1)])

    @unittest.skipUnless(CAPTURE, 'provide NX769J_BATTERY_CAPTURE for an optional closed CDC replay')
    def test_saved_publications(self):
        if __package__:
            from . import nx769j_battery_replay as replay
        else:
            import nx769j_battery_replay as replay
        path = Path(CAPTURE)
        raw = (path/'cdc.raw' if path.is_dir() else path).read_bytes()
        _, _, rows = replay.observations(raw)
        expected, _ = replay.model(rows)
        _, missing = replay.compare(raw, rows, expected)
        self.assertFalse(missing)
        self.assertEqual(self.exercise(rows, 1), [row[:7] for row in expected])


if __name__ == '__main__':
    unittest.main()
