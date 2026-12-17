#!/usr/bin/env python3
"""Host tests for scripts/nx769j-storage-data-role.py."""
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('data_role', HERE / 'nx769j-storage-data-role.py')
data_role = importlib.util.module_from_spec(spec)
spec.loader.exec_module(data_role)
UUID = '8B08A137-2902-40D5-8DC1-44B8F570ABB8'


def superblock(role=0):
    page = bytearray(4096)
    page[32:36] = b'APSB'
    page[40:48] = (2).to_bytes(8, 'little')
    page[240:256] = bytes.fromhex(UUID.replace('-', ''))
    page[704:714] = b'OwnerData\0'
    struct.pack_into('<H', page, 964, role)
    struct.pack_into('<Q', page, 0, data_role.checksum(page))
    return page


def packed(pages):
    table = bytearray()
    content = bytearray()
    for logical_at, page in pages:
        table += struct.pack('<QQ', logical_at, 4096)
        content += page
    header = bytearray(32)
    header[:8] = b'DBRDISK1'
    struct.pack_into('<IIQQ', header, 8, 1, 4096, 0x4000, len(pages))
    return header + table + content


class DataRoleTests(unittest.TestCase):
    def test_sets_every_matching_copy_and_preserves_other_pages(self):
        first, second, other = superblock(), superblock(), bytearray(b'not-a-superblock'.ljust(4096, b'.'))
        blob = packed([(0x1000, first), (0x2000, second), (0x3000, other)])
        original = bytes(blob)
        result = data_role.set_role(blob, UUID)
        self.assertEqual(result['old_role'], 0)
        self.assertEqual(result['changed_copies'], 2)
        logical, pages = data_role.packed_pages(blob)
        self.assertEqual(logical, 0x4000)
        for page_index in (1, 2):
            page = pages[page_index][1]
            self.assertEqual(struct.unpack_from('<H', page, 964)[0], 0x40)
            self.assertEqual(struct.unpack_from('<Q', page, 0)[0], data_role.checksum(page))
        self.assertEqual(pages[3][1], other)
        self.assertNotEqual(hashlib.sha256(original).digest(), hashlib.sha256(blob).digest())

    def test_already_data_is_a_noop(self):
        blob = packed([(0x1000, superblock(0x40))])
        before = bytes(blob)
        result = data_role.set_role(blob, UUID)
        self.assertEqual(result['changed_copies'], 0)
        self.assertEqual(bytes(blob), before)

    def test_bad_checksum_and_wrong_uuid_fail(self):
        bad = packed([(0x1000, superblock())])
        bad[-4096] ^= 1
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            data_role.set_role(bad, UUID)
        good = packed([(0x1000, superblock())])
        with self.assertRaisesRegex(ValueError, 'no APFS volume'):
            data_role.set_role(good, '00000000-0000-4000-8000-000000000000')

    def test_cli_never_overwrites(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.dbr'
            output = Path(directory) / 'output.dbr'
            source.write_bytes(packed([(0x1000, superblock())]))
            command = [sys.executable, str(HERE / 'nx769j-storage-data-role.py'), str(source), str(output),
                       '--volume-uuid', UUID]
            completed = subprocess.run(command, check=True, capture_output=True, text=True)
            report = json.loads(completed.stdout)
            self.assertEqual(report['changed_copies'], 1)
            self.assertFalse(report['device_verified'])
            before = output.read_bytes()
            refused = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(refused.returncode, 0)
            self.assertEqual(output.read_bytes(), before)


if __name__ == '__main__':
    unittest.main(verbosity=2)
