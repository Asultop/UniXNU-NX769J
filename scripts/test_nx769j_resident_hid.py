#!/usr/bin/env python3
"""Host checks for the resident IOHIDFamily embed path."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ResidentHidTest(unittest.TestCase):
    def test_resident_touch_uses_native_hid_report_3(self):
        keys = (ROOT / 'scripts/build-nx769j-keys.py').read_text()
        display = (ROOT / 'scripts/build-nx769j-native-display.py').read_text()
        resident = (ROOT / 'package/drivers/Nx769jResidentIo.c').read_text()
        family = (ROOT / 'package/hid/Nx769jHidFamily.c').read_text()
        native = (ROOT / 'package/keys/NativeHidInput.cpp').read_text()
        goodix = (ROOT / 'package/touch/GoodixTouch.cpp').read_text()
        self.assertIn("XNU_RESIDENT_IO", keys)
        self.assertIn('NativeHidInput.cpp', keys)
        self.assertIn('NX769J_RESIDENT_HID=1', display)
        self.assertIn('#ifndef NX769J_RESIDENT_HID', resident)
        self.assertIn('nx769j_hid_family_boot', family)
        self.assertIn('nx769j_hid_family_boot', native)
        self.assertIn('report[0] != 3', native)
        self.assertIn('if (started) return;', goodix)


if __name__ == '__main__':
    unittest.main()
