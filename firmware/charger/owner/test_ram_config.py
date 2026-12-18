#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Offline checks for the R27 FREEFORM-only addition."""

from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ram_config as cfg

ROOT = cfg.ROOT
BASE = ROOT / "out/r27/loader1/normal.fd"
DONOR = ROOT / "out/vectors-59dac3a/SILICIUM_UEFI.fd"
STOCK = Path("D:/FastBOOT" if sys.platform == "win32" else "/mnt/d/FastBOOT") / (
    "NX769J/HyperOS4/Firmware/Firmware/uefi.img")
CORE = ROOT / "out/ios27/core/scripts"
MU = ROOT / "out/r24-uefi/wsl-path.txt"


def compress(data):
    # Mu omits the end marker. Some hosts reject a stream containing both
    # that marker and a known decoded length.
    tool = MU.read_text().strip() + "/Mu_Basecore/BaseTools/Source/C/bin/LzmaCompress"
    prefix = ["wsl", "-e"] if sys.platform == "win32" else []
    digest = subprocess.check_output([*prefix, "sha256sum", tool], timeout=30).split()[0]
    if digest.decode() != cfg.COMPRESSOR:
        raise ValueError("Expected pinned Mu compressor")
    scratch = ROOT / "out/r27-fv"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        (Path(tmp) / "input").write_bytes(data)
        # WSL can retain its working directory briefly after process exit.
        folder = Path(tmp).name
        subprocess.run([*prefix, tool, "-e", "-o", folder + "/output", folder + "/input"],
                       cwd=scratch, check=True, timeout=120, stdout=subprocess.DEVNULL)
        return (Path(tmp) / "output").read_bytes()


class InputTests(unittest.TestCase):
    def test_wrong_source_before_parsing(self):
        with self.assertRaisesRegex(ValueError, "donor or HyperOS4"):
            cfg.config_file(None, b"untrusted", b"untrusted")


@unittest.skipUnless(all(p.exists() for p in (BASE, DONOR, STOCK, CORE, MU)),
                     "Needs the R27 loader, donor, HyperOS4 UEFI, UniXNU scripts and Mu")
class ConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(CORE))
        from unixnu import boot_template
        cls.bt = boot_template
        cls.base, cls.donor, cls.stock = BASE.read_bytes(), DONOR.read_bytes(), STOCK.read_bytes()
        if cfg.sha(cls.base) != cfg.LOADER:
            raise ValueError("Unexpected R27 loader")
        cls.fd, cls.report = cfg.include_config(cls.bt, cls.base, cls.donor, cls.stock, compress)
        cls.expanded = cls.bt.compressed_volume(cls.fd)[4]

    def test_only_config_added(self):
        bt = self.bt
        self.assertEqual(self.report["fd_sha256"],
                         "865d795a135cec499af156fd9cd33a97fe2a5343a81ac82c56578b3d7d02baef")
        self.assertEqual(self.fd[:0x11000], self.base[:0x11000])
        self.assertEqual(len(self.fd), 0x300000)
        before = bt.fv_files(bt.compressed_volume(self.base)[4], 8)[2]
        _, length, after = bt.fv_files(self.expanded, 8)
        self.assertEqual(length, 0x407000)
        self.assertEqual(len(before), 42)
        self.assertEqual(before, after[:-1])
        _, guid, item = after[-1]
        self.assertEqual(guid, cfg.GUID)
        self.assertEqual(item[18], 2)
        self.assertEqual([t for _, t, _ in bt.sections(item, 24, len(item))], [0x15, 0x19])
        # Independently use the board extractor for the name, payload and DEPEX.
        parser = runpy.run_path(str(ROOT / "scripts/extract-uefi-drivers.py"))

        def read(image):
            row, = (f for f in parser["flatten"](parser["collect"](image))
                    if f["name"] == "uefipil.cfg")
            self.assertFalse(row["depex"] or row["nested"])
            return row["payload"]

        self.assertEqual(read(self.fd), read(self.stock))

    def test_input_drift_and_duplicate(self):
        with self.assertRaisesRegex(ValueError, "donor or HyperOS4"):
            cfg.config_file(self.bt, self.donor, self.stock[:-1])
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            cfg.include_config(self.bt, self.fd, self.donor, self.stock, compress)

    def test_changed_sec(self):
        data = bytearray(self.fd)
        data[0x2000] ^= 1
        with self.assertRaisesRegex(ValueError, "Outer firmware"):
            cfg.verify_config(self.bt, self.base, bytes(data), self.donor, self.stock)

    def test_changed_apriori_and_executable_injection(self):
        files = self.bt.fv_files(self.expanded, 8)[2]
        order = next(at for at, guid, _ in files if guid == cfg.APRIORI)
        raw = files[-1][0] + 24 + 28
        for at, value in ((order + 28, self.expanded[order + 28] ^ 1), (raw + 3, 0x10)):
            with self.subTest(offset=at):
                changed = bytearray(self.expanded)
                changed[at] = value
                fd = cfg._wrap(self.bt, self.base, compress(changed))
                with self.assertRaisesRegex(ValueError, "expanded contents"):
                    cfg.verify_config(self.bt, self.base, fd, self.donor, self.stock)

    def test_size_limits(self):
        original = self.bt.compressed_volume(self.base)[4]
        with self.assertRaisesRegex(ValueError, "Expanded FV"):
            cfg._append(self.bt, original, bytes(0x10000))
        with self.assertRaisesRegex(ValueError, "FD overflow"):
            cfg._wrap(self.bt, self.base, bytes(len(self.base)))


if __name__ == "__main__":
    unittest.main()
