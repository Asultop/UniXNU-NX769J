#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Offline provider archive checks. Run under WSL with Python 3."""
from pathlib import Path
import runpy
import struct
import unittest
from uuid import UUID

if __package__:
    from . import ram_providers as packer
else:
    import ram_providers as packer

BASE = Path("/mnt/d/FastBOOT/NX769J")
STOCK = BASE / "HyperOS4/Firmware/Firmware/uefi.img"
OFFICIAL = BASE / "Official/9008/uefi.img"
NAMES = """SmemDxe DALSys HWIODxeDriver ChipInfo PlatformInfoDxeDriver ULogDxe
CmdDbDxe PwrUtilsDxe NpaDxe RpmhDxe VcsDxe ClockDxe ICBDxe ShmBridgeDxeLA
ScmDxeCompat PILProxyDxe PILDxe RscDxe""".split()


def flip(data, offset):
    changed = bytearray(data)
    changed[offset] ^= 1
    return bytes(changed)


class Providers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = packer.extract(STOCK.read_bytes())
        cls.image = packer.assemble(cls.rows)
        cls.blob = packer.pack(cls.image)

    def test_fresh_extraction_and_layout(self):
        fresh = packer.extract(STOCK.read_bytes())
        self.assertEqual(packer.pack(packer.assemble(fresh)), self.blob)
        self.assertEqual(self.blob[:13], bytes.fromhex("5d00008000") + struct.pack("<Q", 1515520))
        self.assertEqual(len(self.blob), 234689)
        self.assertEqual(struct.unpack_from("<8s4I", self.image), (b"NXPROV01", 4096, 144, 18, 1515520))
        self.assertEqual(self.image[64 + 18 * 144:4096], bytes(4096 - 64 - 18 * 144))
        records = packer.verify(self.blob)
        self.assertEqual([r["name"] for r in records], NAMES)
        self.assertEqual([r["name"] for r in records if not r["depex"]], ["ShmBridgeDxeLA", "ScmDxeCompat"])
        cursor = 4096
        for record, stock in zip(records, fresh):
            self.assertEqual(UUID(record["guid"]).bytes_le.hex(), stock["guid"])
            self.assertEqual(bytes.fromhex(record["depex"]), stock["depex"])
            self.assertEqual(record["offset"], cursor)
            end = cursor + record["size"]
            self.assertEqual(self.image[cursor:end], stock["payload"])
            self.assertEqual(record["sha256"], packer.sha(stock["payload"]))
            cursor = end
        self.assertEqual(cursor, len(self.image))

    def test_membership_and_order(self):
        extra = dict(self.rows[0], name="UFSDxe")
        for rows in (self.rows[:-1], self.rows + [extra], [extra] + self.rows[1:],
                     self.rows[:1] + self.rows[:1] + self.rows[2:], self.rows[::-1]):
            with self.assertRaises(ValueError):
                packer.assemble(rows)
        # Exchange same-sized AArch64 binaries while retaining the table.
        rows = self.rows.copy()
        rows[2], rows[4] = (dict(rows[2], payload=rows[4]["payload"]),
                            dict(rows[4], payload=rows[2]["payload"]))
        with self.assertRaisesRegex(ValueError, "PE digest"):
            packer.assemble(rows)

    def test_ffs_metadata_and_machine(self):
        row = self.rows[0]
        offset, = struct.unpack_from("<I", row["payload"], 60)
        for delta in (4, 24, 92):
            with self.assertRaisesRegex(ValueError, "AArch64"):
                packer.assemble([dict(row, payload=flip(row["payload"], offset + delta))] + self.rows[1:])
        for change in (dict(type=6), dict(guid=self.rows[1]["guid"]), dict(depex=b"\x07\x08"),
                       dict(depex=b""), dict(depex=bytes(61))):
            with self.assertRaises(ValueError):
                packer.assemble([dict(row, **change)] + self.rows[1:])

    def test_changed_release(self):
        with self.assertRaisesRegex(ValueError, "uefi.img"):
            packer.extract(flip(STOCK.read_bytes(), 0))
        for i, row in enumerate(self.rows):
            with self.subTest(name=row["name"]), self.assertRaisesRegex(ValueError, "PE digest"):
                rows = self.rows.copy()
                rows[i] = dict(row, payload=flip(row["payload"], -1))
                packer.assemble(rows)

    @unittest.skipUnless(OFFICIAL.is_file(), "Optional Official firmware comparison unavailable")
    def test_official_build_substitution(self):
        source = OFFICIAL.read_bytes()
        self.assertEqual(packer.sha(source), "a22f44633ce6e861e650fdc745fead1b2e50120c12e889d506d022f6ce84bd53")
        with self.assertRaisesRegex(ValueError, "uefi.img"):
            packer.extract(source)
        ffs = runpy.run_path(str(packer.ROOT / "scripts/extract-uefi-drivers.py"))
        other = {r["name"]: r["payload"] for r in ffs["flatten"](ffs["collect"](source)) if r["name"] in NAMES}
        identical = []
        for i, row in enumerate(self.rows):
            pe = other[row["name"]]
            self.assertEqual(len(pe), len(row["payload"]))
            if pe == row["payload"]:
                identical.append(row["name"])
                continue
            with self.subTest(name=row["name"]), self.assertRaisesRegex(ValueError, "PE digest"):
                rows = self.rows.copy()
                rows[i] = dict(row, payload=pe)
                packer.assemble(rows)
        self.assertEqual(identical, ["ShmBridgeDxeLA", "ScmDxeCompat"])

    def test_corruption_and_trailing_bytes(self):
        for data in (self.image, self.blob):
            check = packer.audit if data is self.image else packer.verify
            for offset in (0, 5, 13, 64, 4095, 4096, -1):
                with self.assertRaises(ValueError):
                    check(flip(data, offset))
            for invalid in (data[:-1], data + self.rows[0]["payload"]):
                with self.assertRaises(ValueError):
                    check(invalid)


if __name__ == "__main__":
    unittest.main()
