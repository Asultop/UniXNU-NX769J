"""Exercise the offline inventory without proprietary inputs."""
import struct
import unittest
import xml.etree.ElementTree as ET

from prepare_pil import APRIORI, apriori, slots


def module(guid, name="", payload=b"", nested=()):
    return dict(guid=guid.hex(), name=name, payload=payload, nested=nested)


class Preparation(unittest.TestCase):
    def setUp(self):
        self.xml = ET.Element("data")
        self.entries = []
        for name, first in (("modem_a", 4614), ("modem_b", 355418)):
            ET.SubElement(self.xml, "program", label=name, filename="modem.img",
                          start_sector=str(first), physical_partition_number="4",
                          SECTOR_SIZE_IN_BYTES="4096", num_partition_sectors="89600",
                          file_sector_offset="0", sparse="false")
            self.entries.append(struct.pack("<32xQQ8x72s", first, first + 89599,
                                            name.encode("utf-16le")))

    def test_package_describes_both_slots(self):
        self.assertEqual(set(slots(self.xml, self.entries)), {"modem_a", "modem_b"})

    def test_ambiguous_gpt(self):
        with self.assertRaisesRegex(ValueError, "GPT extent"):
            slots(self.xml, self.entries + self.entries[:1])

    def test_wrong_lun(self):
        self.xml[0].set("physical_partition_number", "0")
        with self.assertRaisesRegex(ValueError, "mapping"):
            slots(self.xml, self.entries)

    def test_shared_list_is_volume_local(self):
        a, b = b"a" * 16, b"b" * 16
        order = module(bytes.fromhex(APRIORI), payload=a + b)
        rows = [module(a, nested=[order, module(a, "Fat")]),
                module(b, nested=[order, module(b, "PILDxe")])]
        self.assertEqual([v["local"] for v in apriori(rows)], [["Fat"], ["PILDxe"]])

    def test_bad_apriori(self):
        for data in (b"", b"x" * 15, b"x" * 32):
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                list(apriori([module(bytes.fromhex(APRIORI), payload=data)]))


if __name__ == "__main__":
    unittest.main()
