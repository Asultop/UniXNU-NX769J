#!/usr/bin/env python3
"""Validate the authenticated Magic9 60/90/120 Hz switch packet extraction."""
from pathlib import Path
import importlib.util
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("nx769j_panel_modes", ROOT / "scripts/nx769j_panel_modes.py")
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


@unittest.skipUnless(MODULE.DEFAULT_ABL.is_file() and MODULE.DEFAULT_DTBO.is_file(),
                     "authenticated ABL/dtbo inputs are not present")
class PanelModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.modes = MODULE.load_modes(MODULE.DEFAULT_ABL, MODULE.DEFAULT_DTBO)

    def test_authenticated_modes_and_packet_counts(self):
        self.assertEqual([mode["hz"] for mode in self.modes], [60, 90, 120])
        self.assertEqual([len(mode["on"]) for mode in self.modes], [211, 211, 246])
        self.assertEqual([len(mode["switch"]) for mode in self.modes], [36, 34, 38])
        self.assertEqual({mode["transfer_time_us"] for mode in self.modes}, {6235})

    def test_120_switch_is_the_complete_stateful_sequence(self):
        rows = self.modes[2]["switch"]
        self.assertEqual(rows[0]["payload"], "fe40")
        self.assertEqual(rows[1]["payload"], "bd05")
        self.assertEqual(rows[2]["payload"], "fe5a")
        self.assertEqual(rows[-1]["payload"], "fe00")
        self.assertEqual(rows[-1]["flags"], 0)
        self.assertEqual([row["payload"] for row in rows].count("5c0b0d080402"), 1)
        self.assertEqual([row["payload"] for row in rows].count("5c0b00080402"), 1)
        self.assertTrue(all(row["type"] == 0x39 and row["wait_ms"] == 0 for row in rows))

    def test_c_emission_is_deterministic(self):
        first = MODULE.c_array("kNx769jSwitch120", self.modes[2]["switch"])
        second = MODULE.c_array("kNx769jSwitch120", self.modes[2]["switch"])
        self.assertEqual(first, second)
        self.assertIn("static const NX769J_DSI_PACKET kNx769jSwitch120[38]", first)
        self.assertIn("{0x39,0x40,0,2,{0xfe, 0x40}}", first)
        generated = ROOT / "package/display/Nx769jPanelModes.h"
        self.assertEqual(MODULE.c_header(self.modes), generated.read_text(encoding="utf-8"))

    def test_packet_parser_rejects_truncation(self):
        with self.assertRaises(ValueError):
            MODULE.packets(b"\x39\x00\x00\x00\x00\x00\x02\xfe")


if __name__ == "__main__":
    unittest.main()
