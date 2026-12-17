#!/usr/bin/env python3
"""Host tests for the NX769J camera inventory and generated tables."""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "scripts" / "nx769j_camera.py"
HEADER = ROOT / "package" / "camera" / "Nx769jCameraTables.h"
SOURCE = ROOT / "package" / "camera" / "PadCamera.cpp"
CAMERA_DIR = Path(os.environ.get("NX769J_CAMERA_DIR", r"D:\UniXNU-NX769J\camera-analysis\vendor-camera\camera"))
DTBO = Path(os.environ.get("NX769J_DTBO", r"D:\FastBOOT\NX769J\Official\9008\dtbo.img"))

spec = importlib.util.spec_from_file_location("nx769j_camera", MODULE)
camera = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = camera
assert spec.loader is not None
spec.loader.exec_module(camera)


@unittest.skipUnless(CAMERA_DIR.is_dir(), "NX769J camera module directory is unavailable")
class CameraTests(unittest.TestCase):
    def test_inventory_contract(self):
        result = camera.inventory(CAMERA_DIR, None)
        self.assertEqual(
            {key: row["logical_camera_type"] for key, row in result["modules"].items()},
            {"gc02m1": 12, "ov16a1q": 1, "ov16e1q": 1, "s5kgn5sp03": 0, "s5kjn1sq03": 10},
        )
        self.assertEqual(
            [(m["output"], m["register_count"]) for m in result["modules"]["s5kgn5sp03"]["modes"]],
            [([8160, 6120], 772), ([4080, 3060], 772), ([4080, 3060], 772), ([2040, 1148], 772), ([1920, 1080], 772)],
        )
        self.assertEqual(
            [(m["output"], m["register_count"]) for m in result["modules"]["ov16a1q"]["modes"]],
            [([4608, 3456], 95), ([2304, 1728], 650)],
        )

    def test_generated_header_matches_sources(self):
        expected = camera.generate_header(CAMERA_DIR)
        self.assertEqual(HEADER.read_text(encoding="utf-8"), expected)
        self.assertIn("S5KGN5SP03", expected)
        self.assertIn("OV16A1Q", expected)
        self.assertIn("kSc1320csMode1920x1080[772]", expected)
        self.assertIn("kSc820csMode1632x1224[650]", expected)

    def test_register_widths_are_preserved(self):
        modules = camera._load_modules(CAMERA_DIR)
        rear = modules["s5kgn5sp03"].modes()[4].registers
        front = modules["ov16a1q"].modes()[1].registers
        self.assertEqual(rear[0].address, 0xFCFC)
        self.assertEqual(rear[0].data_bytes, 2)
        self.assertEqual(front[0].address, 0x0103)
        self.assertEqual(front[0].data_bytes, 1)
        self.assertGreater(len(rear), 700)
        self.assertGreater(len(front), 600)

    def test_corrupt_module_is_rejected(self):
        original = CAMERA_DIR / camera.KNOWN_MODULES["ov16a1q"]
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / original.name
            shutil.copyfile(original, copy)
            data = bytearray(copy.read_bytes())
            data[0x80] ^= 0x01
            copy.write_bytes(data)
            with self.assertRaises(camera.CameraFormatError):
                camera.ChromatixV362Module(copy)

    @unittest.skipUnless(DTBO.is_file(), "NX769J stock DTBO is unavailable")
    def test_dtbo_topology(self):
        topology = camera.read_dtbo_topology(DTBO)
        self.assertEqual(
            {name: (row["role"], row["cci"], row["cci_master"], row["csiphy"], row["mclk"])
             for name, row in topology.items()},
            {
                "qcom,cam-sensor0": ("rear-main", 0, 1, 2, 2),
                "qcom,cam-sensor1": ("front", 1, 0, 3, 4),
                "qcom,cam-sensor2": ("rear-ultrawide", 0, 0, 1, 1),
                "qcom,cam-sensor3": ("rear-aux", 0, 0, 0, 0),
            },
        )

    def test_source_topology_contract(self):
        source = SOURCE.read_text(encoding="utf-8")
        required = (
            "kCamCci1Base", "csiphyStart3LaneCphy", "kCamCsiphy2Cbcr",
            "kCamCsiphy3Cbcr", "kCamMclk2Rcg", "kCamMclk4Rcg",
            "kSc1320csMode1920x1080", "kSc820csMode1632x1224",
            "dataBytes", "NX769J_CAM_REAR_WIDTH", "NX769J_CAM_FRONT_WIDTH",
        )
        for token in required:
            self.assertIn(token, source)
        for stale in ("SC1320CS", "SC820CS", "0x36u", "0x3107u", "else if (rear) csiphyStart3LaneCphy"):
            self.assertNotIn(stale, source)


if __name__ == "__main__":
    unittest.main()
