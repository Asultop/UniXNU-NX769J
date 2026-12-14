"""PMK8550 history across SDAM boundaries and fragmented CDC frames."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from nx769j_cdc_boot import ObserverText


class PonHistoryTests(unittest.TestCase):
    def test_ring(self):
        compiler = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not compiler:
            self.skipTest('C++ compiler required')
        source = Path(__file__).resolve().parents[1] / 'package/keys/tests/PonHistory.cpp'
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'pon.exe'
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror', str(source), '-o', str(exe)], check=True)
            subprocess.run([exe], check=True, timeout=5)

    def test_reboot_and_history(self):
        probe = ObserverText()
        raw = (b'[   36.011]: NX769J PON history banks=2 end=3 entries=58\n'
               b'NX769J PON i=56 state=4 event=06 data=0084\n' * 2 +
               b'NX769J PON i=57 state=0 event=09 data=\r\nNX769J WD ACK 01234567\r\n8040\n'
               b'NX769J reboot pid=1 name=launchd flags=0x400\nNX769J halt type=2\n')
        for byte in raw:
            probe.console(bytes([byte]))
        events = list(probe.progress.events.values())
        self.assertEqual(len(events), 5)
        self.assertIn('PS_HOLD', events[1])
        self.assertIn('UVLO', events[2])
        self.assertIn('OVERTEMP_STAGE3', events[2])
        self.assertIn('launchd', events[3])
        self.assertIn('halt type=2', events[4])
        self.assertIsNone(probe.failure)
        self.assertIsNone(probe.progress.ui_loop)

    def test_failure_and_unsupported_event(self):
        probe = ObserverText()
        probe.console(b'NX769J PON unavailable status=3\nNX769J PON i=12 state=7 event=fe data=ffff\n')
        self.assertEqual(list(probe.progress.events.values()), [
            'NX769J PON unavailable status=3', 'NX769J PON i=12 state=7 event=fe data=ffff'])
