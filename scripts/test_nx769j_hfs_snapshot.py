"""Offline tests for HFSX snapshot metadata. No device or disk image is needed."""
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from nx769j_hfs_snapshot import inspect, win


class HfsSnapshot(unittest.TestCase):
    def setUp(self):
        self.id = '145e162485db3cbd'
        self.vh = bytearray(512)
        struct.pack_into('>IIII', self.vh, 0, 0x48580005, 0x80002000, 0, 25)
        struct.pack_into('>III', self.vh, 40, 4096, win.BLOCKS, 624827)
        self.vh[104:112] = bytes.fromhex(self.id)
        self.backup = self.vh.copy()
        self.backup[6] |= 1
        self.info = bytearray(struct.pack('>I32xQQ', 1, 26*4096, 8 << 20))
        self.header = bytearray(struct.pack('<IIQQQIIII', 0x4a4e4c78, 0x12345678,
                                           7659520, 958464, 8 << 20, 98304, 0, 4096, 1525336))
        self.parts = {1024: self.vh, win.BYTES-1024: self.backup,
                      25*4096: self.info, 26*4096: self.header}

    def check(self):
        return inspect(lambda pos, n: self.parts[pos][:n], self.id)

    def test_pending_after_wrap(self):
        result = self.check()
        self.assertFalse(result['headers'][0]['clean'])
        self.assertTrue(result['headers'][1]['clean'])
        self.assertTrue(result['journal']['pending'])
        struct.pack_into('<QQ', self.header, 8, 8 << 20, 4096)
        self.assertFalse(self.check()['journal']['pending'])

    def test_identity(self):
        self.backup[104] ^= 1
        with self.assertRaisesRegex(ValueError, 'identity'):
            self.check()

    def test_info(self):
        for first in (0, 25*4096, 26*4096+1, win.BYTES-(8 << 20), 1 << 63):
            with self.subTest(first=first), self.assertRaisesRegex(ValueError, 'extent'):
                struct.pack_into('>Q', self.info, 36, first)
                self.check()
        self.info[3] = 3
        with self.assertRaisesRegex(ValueError, 'internal'):
            self.check()

    def test_endpoints(self):
        for at in (0, 512, 4097, (8 << 20)+512):
            with self.subTest(at=at), self.assertRaisesRegex(ValueError, 'header'):
                struct.pack_into('<Q', self.header, 16, at)
                self.check()
        del self.header[-1]
        with self.assertRaisesRegex(ValueError, 'short'):
            self.check()


if __name__ == '__main__':
    unittest.main()
