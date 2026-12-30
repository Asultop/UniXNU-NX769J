"""Fault-injection tests for the NX769J APFS Data provisioner."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
TOOL = REPO / 'tools' / 'nx769j_data_provision.py'
SPEC = importlib.util.spec_from_file_location('nx769j_data_provision', TOOL)
assert SPEC and SPEC.loader
PROVISION = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = PROVISION
SPEC.loader.exec_module(PROVISION)

UUID_TEXT = '8B08A137-2902-40D5-8DC1-44B8F570ABB8'


def apsb(uuid_text=UUID_TEXT, role=PROVISION.APFS_ROLE_DATA):
    block = bytearray(PROVISION.SECTOR_BYTES)
    block[32:36] = b'APSB'
    block[PROVISION.UUID_OFFSET:PROVISION.UUID_OFFSET + 16] = PROVISION.uuid_bytes(uuid_text)
    struct.pack_into('<H', block, PROVISION.APFS_ROLE_OFFSET, role)
    struct.pack_into('<Q', block, 0, PROVISION.fletcher64(block[8:]))
    return bytes(block)


def dbr_bytes(extents, logical_size=PROVISION.LOGICAL_BYTES):
    header = struct.pack('<8sIIQQ', PROVISION.DBR_MAGIC, PROVISION.DBR_VERSION,
                         PROVISION.SECTOR_BYTES, logical_size, len(extents))
    table = b''.join(struct.pack('<QQ', offset, len(data)) for offset, data in extents)
    return header + table + b''.join(data for _, data in extents)


class FaultTests(unittest.TestCase):
    def write(self, content):
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(directory, True))
        path = directory / 'data.dbr'
        path.write_bytes(content)
        return path

    def test_range_escape_is_rejected(self):
        path = self.write(dbr_bytes([
            (PROVISION.LOGICAL_BYTES, apsb()),
        ]))
        with self.assertRaisesRegex(PROVISION.ValidationError, 'escapes the logical stream'):
            PROVISION.parse_dbr(path, expected_file_sha256=None)

    def test_bad_reordered_extents_are_rejected(self):
        path = self.write(dbr_bytes([
            (PROVISION.SECTOR_BYTES, apsb()),
            (0, bytes(PROVISION.SECTOR_BYTES)),
        ]))
        with self.assertRaisesRegex(PROVISION.ValidationError, 'overlaps or reorders'):
            PROVISION.parse_dbr(path, expected_file_sha256=None)

    def test_input_hash_mismatch_is_rejected(self):
        path = self.write(dbr_bytes([(0, apsb())]))
        with self.assertRaisesRegex(PROVISION.ValidationError, 'DBR SHA-256'):
            PROVISION.parse_dbr(path, expected_file_sha256='0' * 64)

    def test_absent_edl_is_rejected(self):
        with self.assertRaisesRegex(PROVISION.DeviceIdentityError, 'expected exactly one'):
            PROVISION.require_exact_edl([], timeout=0)

    def test_wrong_edl_location_is_rejected(self):
        port = SimpleNamespace(device='COM10', vid=0x05c6, pid=0x9008,
                               location='9-9.9', hwid='USB VID:PID=05C6:9008')
        with self.assertRaisesRegex(PROVISION.DeviceIdentityError, 'expected COM10 at 1-2.2'):
            PROVISION.require_exact_edl([port], timeout=0)

    def test_stale_readback_is_rejected(self):
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(directory, True))
        path = directory / 'readback.img'
        path.write_bytes(b'R' * PROVISION.SECTOR_BYTES)
        started_ns = path.stat().st_mtime_ns + 1_000_000_000
        with self.assertRaisesRegex(PROVISION.ReadbackError, 'stale'):
            PROVISION.validate_readback_artifact(
                path, expected_size=PROVISION.SECTOR_BYTES, started_ns=started_ns)

    def test_readback_hash_mismatch_is_rejected(self):
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(directory, True))
        path = directory / 'readback.img'
        path.write_bytes(b'A' * PROVISION.SECTOR_BYTES)
        expected = hashlib.sha256(b'B' * PROVISION.SECTOR_BYTES).hexdigest()
        with self.assertRaisesRegex(PROVISION.ReadbackError, 'readback SHA-256'):
            PROVISION.compare_readback(path, expected)


class SuccessTests(unittest.TestCase):
    def test_repository_geometry_is_the_documented_tail(self):
        geometry = PROVISION.validate_board_geometry()
        self.assertEqual(geometry.target_lba, 120856320)
        self.assertEqual(geometry.target_count, 1048576)
        self.assertEqual(geometry.target_lba + geometry.target_count - 1, 121904895)
        self.assertEqual(geometry.target_bytes, 4 << 30)

    def test_present_edl_identity_is_accepted(self):
        port = SimpleNamespace(device=r'\\.\COM10', vid=0x05c6, pid=0x9008,
                               location='1-2.2', hwid='USB VID:PID=05C6:9008')
        identity = PROVISION.require_exact_edl([port], timeout=0)
        self.assertEqual(identity.device, 'COM10')
        self.assertEqual(identity.location, '1-2.2')

    def test_xml_is_bounded_lun_zero_program_or_readback_descriptor(self):
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(directory, True))
        path = directory / 'readback.xml'
        tree = PROVISION.transfer_xml(start_lba=120856320, sector_count=1048576,
                                      filename='readback.img', label='DataReadback')
        PROVISION.write_xml(path, tree)
        root = ET.parse(path).getroot()
        self.assertEqual(root.tag, 'data')
        child = root.find('program')
        self.assertIsNotNone(child)
        self.assertEqual(child.attrib['physical_partition_number'], '0')
        self.assertEqual(child.attrib['start_sector'], '120856320')
        self.assertEqual(child.attrib['num_partition_sectors'], '1048576')
        self.assertEqual(child.attrib['SECTOR_SIZE_IN_BYTES'], '4096')
        self.assertEqual(child.attrib['sparse'], 'false')
        self.assertIsNone(root.find('power'))

    def test_small_logical_stream_materializes_and_hashes(self):
        logical_size = 2 * PROVISION.SECTOR_BYTES
        content = dbr_bytes([(PROVISION.SECTOR_BYTES, apsb())], logical_size=logical_size)
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(directory, True))
        source = directory / 'small.dbr'
        source.write_bytes(content)
        image = PROVISION.parse_dbr(source, expected_file_sha256=None,
                                    expected_logical_size=logical_size)
        expected = PROVISION.logical_sha256(image, 4096)
        materialized = PROVISION.materialize_logical_stream(image, directory / 'logical.img')
        self.assertEqual(materialized['sha256'], expected)
        self.assertEqual((directory / 'logical.img').read_bytes()[:PROVISION.SECTOR_BYTES],
                         bytes(PROVISION.SECTOR_BYTES))

    def test_command_plan_has_no_reset(self):
        plan = PROVISION.command_plan(PROVISION.DEFAULT_TOOLKIT, PROVISION.DEFAULT_PROGRAMMER,
                                      Path('logical.img'), 'required')
        self.assertFalse(plan['automatic_reset'])
        self.assertNotIn('--reset', json.dumps(plan))


if __name__ == '__main__':
    unittest.main(verbosity=2)
