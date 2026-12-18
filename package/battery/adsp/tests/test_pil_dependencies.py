"""Exercise DEPEX checks independently of the local FD and vendor files."""

from pathlib import Path
import runpy
import unittest
from uuid import UUID

dependencies = runpy.run_path(
    str(Path(__file__).resolve().parents[4] / "scripts/prepare-nx769j-pil-firmware.py")
)["dependencies"]


class DependencyTests(unittest.TestCase):
    guid = UUID("ae37b942-457f-4c91-a196-d9669fd347a3")

    def check(self, data, other=b""):
        return dependencies(
            dict(
                consumer=dict(type=7, payload=self.guid.bytes_le, depex=data),
                other=dict(type=7, payload=other, depex=b""),
            ),
            ["consumer"],
        )

    def test_consumer_cannot_supply_its_own_reference(self):
        data = b"\x02" + self.guid.bytes_le + b"\x08"
        self.assertEqual(self.check(data)["missing_references"], [str(self.guid)])
        report = self.check(data, self.guid.bytes_le)
        self.assertEqual(report["missing_references"], [])
        self.assertFalse(report["installation_verified"])

    def test_reject_bad_expression(self):
        for data in (b"\x02", b"\x03\x08", b"\x06", b"\x06\x08\x06", b"\x06\x06\x08"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.check(data)

    def test_true_and(self):
        data = b"\x06\x02" + self.guid.bytes_le + b"\x03\x08"
        self.assertEqual(self.check(data)["expressions"]["consumer"], f"TRUE AND {self.guid}")


if __name__ == "__main__":
    unittest.main()
