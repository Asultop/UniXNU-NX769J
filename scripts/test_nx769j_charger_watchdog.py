#!/usr/bin/env python3
"""Host checks for the NX769J charger watchdog config patch."""
from pathlib import Path
import runpy
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = runpy.run_path(str(ROOT / "scripts/patch-nx769j-charger-watchdog.py"))


class ChargerWatchdogPatchTests(unittest.TestCase):
    def stock_fixture(self):
        data = bytearray(PATCH["STOCK_BYTES"])
        data[PATCH["POLICY_OFFSET"]] = ord("2")
        self.assertEqual(data[PATCH["POLICY_OFFSET"]:PATCH["POLICY_OFFSET"] + 1], b"2")
        return bytes(data)

    def test_patch_changes_only_the_exit_policy(self):
        stock = self.stock_fixture()
        patched = PATCH["patch_image"](stock, require_stock_identity=False)
        self.assertEqual(len(patched), len(stock))
        differences = [index for index, pair in enumerate(zip(stock, patched)) if pair[0] != pair[1]]
        self.assertEqual(differences, [PATCH["POLICY_OFFSET"]])
        self.assertEqual(patched[PATCH["POLICY_OFFSET"]:PATCH["POLICY_OFFSET"] + 1], b"1")

    def test_wrong_size_or_value_is_refused(self):
        with self.assertRaisesRegex(ValueError, "expected 8751"):
            PATCH["patch_image"](b"short", require_stock_identity=False)
        stock = bytearray(self.stock_fixture())
        stock[PATCH["POLICY_OFFSET"]] = ord("1")
        with self.assertRaisesRegex(ValueError, "unexpected EnableChargerWdog"):
            PATCH["patch_image"](bytes(stock), require_stock_identity=False)

    def test_atomic_writer_refuses_an_existing_output(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "QcomChargerCfg.cfg"
            target.write_bytes(b"old")
            with self.assertRaises(FileExistsError):
                PATCH["write_atomic"](target, b"new", overwrite=False)
            self.assertEqual(target.read_bytes(), b"old")
            PATCH["write_atomic"](target, b"new", overwrite=True)
            self.assertEqual(target.read_bytes(), b"new")


if __name__ == "__main__":
    unittest.main()
