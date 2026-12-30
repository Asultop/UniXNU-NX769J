#!/usr/bin/env python3
"""Local SHNGDATA metadata and two-copy checks on synthetic files."""
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import nx769j_hfs_survey as survey


def metadata(*, pages=None, seed=None, generation=1, indexes=(0, 7, 8)):
    pages = survey.OVERLAY_PAGES if pages is None else pages
    seed = seed or bytes.fromhex(survey.OVERLAY_SEED)
    header = bytearray(4096)
    struct.pack_into('<8sIIQ32sI', header, 0, b'SHNGDATA', 1, 64, pages, seed, generation)
    struct.pack_into('<I', header, 60, zlib.crc32(header[:60]))
    bitmap = bytearray(4096 * survey.BITMAP_BLOCKS)
    for index in indexes:
        bitmap[index // 8] |= 1 << (index % 8)
    page = bytearray(4096)
    struct.pack_into('<Q', page, 16, 14)
    struct.pack_into('<4sIQ', page, 32, b'NXSB', 4096, pages)
    struct.pack_into('<Q', page, 0, survey.disk.provision.fletcher64(page[8:]))
    return header, bitmap, page


class Metadata(unittest.TestCase):
    def test_read_budget_uses_full_uncompressed_next_pass(self):
        with patch.object(survey.shutil, 'disk_usage') as space:
            for count in (1, 14, 18):
                limit = (count * 512 + 2048) << 20
                space.return_value.free = limit
                with self.assertRaisesRegex(ValueError, 'space'):
                    survey.require_phase_space(Path('.'), count)
                space.return_value.free += 1
                survey.require_phase_space(Path('.'), count)
            for count in (0, 19):
                with self.assertRaises(ValueError):
                    survey.require_phase_space(Path('.'), count)

    def test_historical_layout(self):
        values = metadata(generation=0x11223344, indexes=(0, 8, 4349, 1048575))
        result = survey.overlay_metadata(*values)
        self.assertEqual(result['last_lba'] - result['first_lba'] + 1, 1048609)
        self.assertEqual(result['generation'], 0x11223344)
        self.assertTrue(result['historical_seed_match'] and result['crc32_ok'])
        self.assertEqual(result['bitmap_blocks'], 32)
        self.assertEqual(result['highest_present_page'], 1048575)
        self.assertEqual(result['present_pages'], 4)
        self.assertEqual(result['missing_pages'], 1048572)
        self.assertEqual(result['nxsb']['xid'], 14)
        self.assertTrue(result['nxsb']['valid'] and result['seed_required'])
        self.assertFalse(result['seed_verified'] or result['standalone_apfs_verified'])
        self.assertFalse(result['page_data_verified'])

    def test_unknown_damaged_or_foreign_preserved(self):
        for position in (0, 8, 12, 16, 24, 56, 60):
            header, bits, page = metadata()
            header[position] ^= 1
            result = survey.overlay_metadata(header, bits, page)
            self.assertEqual(result['status'], 'unknown_format' if not position else 'invalid_header')
            self.assertTrue(result['preserve'])
            self.assertFalse(result['reuse_authorized'])
            self.assertNotIn('present_pages', result)
        for values, reason in ((metadata(pages=65536), 'foreign_geometry'),
                               (metadata(seed=b'x' * 32), 'foreign_seed'),
                               ((bytes(4096), bytes(32 * 4096), bytes(4096)), 'unknown_format')):
            result = survey.overlay_metadata(*values)
            self.assertEqual(result['status'], reason)
            self.assertTrue(result['preserve'])
            self.assertFalse(result['standalone_apfs_verified'])

    def test_unmarked_or_corrupt_nxsb(self):
        result = survey.overlay_metadata(*metadata(indexes=(1, 7)))
        self.assertEqual(result['nxsb'], {'present': False, 'valid': False})
        header, bits, page = metadata()
        page[90] ^= 1
        result = survey.overlay_metadata(header, bits, page)
        self.assertEqual(result['status'], 'invalid_nxsb')
        self.assertFalse(result['nxsb']['checksum_ok'])
        with self.assertRaisesRegex(ValueError, 'short'):
            survey.overlay_metadata(header, bits[:-1], page)

    def test_no_claim_even_when_all_bits_set(self):
        header, bits, page = metadata()
        bits[:] = b'\xff' * len(bits)
        result = survey.overlay_metadata(header, bits, page)
        self.assertEqual(result['missing_pages'], 0)
        self.assertFalse(result['standalone_apfs_verified'])
        self.assertFalse(result['reuse_authorized'])


class LocalCapture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # One MiB per local chunk instead of 512 MiB. Keep the same boundary
        # between the last bitmap block and the first payload block.
        first = survey.hfs.FIRST + 22 * 256 - 2
        self.enterContext(patch.multiple(survey, CHUNK=256, OVERLAY_PAGES=2048,
                                         BITMAP_BLOCKS=1, OVERLAY_FIRST=first, OVERLAY_LAST=first + 2049))
        header, bits, nx = metadata(indexes=(0, 256, 2047))
        self.items = {}
        rows = []
        for index in [6, 7, *range(16, 32)]:
            data = bytearray(survey.MIB)
            if index == 21:
                data[-8192:] = header + bits
            if index == 22:
                data[:4096] = nx
            if index == 25:
                data[33] = 1  # Stale nonzero page with no bitmap bit.
            if index == 29:
                data[-1] = 9
            if 21 <= index <= 29:
                for prefix in ('scan', 'verify'):
                    folder = self.root / f'{prefix}-{index:02}'
                    folder.mkdir()
                    path = folder / 'data.bin'
                    path.write_bytes(data)
                    self.items[prefix, index] = path
            rows.append(dict(index=index, lba=survey.hfs.FIRST + index * 256, sectors=256,
                             sha256=hashlib.sha256(data).hexdigest(),
                             nonzero_mib=[0] if any(data) else []))
        backup = [dict(index=i) for i in (*range(6), *range(8, 16))]
        self.record = dict(lun=0, sector_bytes=4096, gpt=survey.GPT, manifest=survey.hfs.MANIFEST,
                           owner=survey.OWNER, passes=[rows, rows, backup], writes=[], reuse_authorized=False)
        self.manifest = self.root / 'survey.json'
        self.manifest.write_text(json.dumps(self.record))

    def test_local_only_no_hardware_or_rewrite(self):
        original = self.manifest.read_bytes()
        self.items['verify', 29].unlink()
        with patch.object(survey, 'geometry', side_effect=AssertionError('hardware path')), \
                patch.object(survey.runpy, 'run_path', side_effect=AssertionError('hardware path')):
            result = survey.inspect_only(self.root)
        self.assertEqual(result['present_pages'], 3)
        self.assertEqual(result['metadata_copies'], 2)
        self.assertFalse(result['page_data_verified'] or result['device_access'])
        self.assertEqual(self.manifest.read_bytes(), original)
        with self.assertRaises(FileNotFoundError):
            survey.inspect_only(self.root, True)

    def test_full_stream(self):
        result = survey.inspect_only(self.root, True)
        self.assertTrue(result['page_data_verified'])
        self.assertEqual(result['checked_present_pages'], 3)
        self.assertEqual(result['present_zero_pages'], 1)
        self.assertEqual(result['unmarked_nonzero_pages'], 1)
        h = hashlib.sha256(self.items['scan', 21].read_bytes()[-8192:])
        for index in range(22, 30):
            h.update(self.items['scan', index].read_bytes())
        self.assertEqual(result['overlay_sha256'], h.hexdigest())
        self.assertTrue(result['seed_required'] and result['preserve'])
        self.assertFalse(result['standalone_apfs_verified'])

    def test_detect_bitmap_past_end(self):
        header, bits, page = metadata()
        bits[-1] = 1
        self.assertEqual(survey.overlay_metadata(header, bits, page)['status'], 'out_of_bounds_bitmap')

    def test_metadata_or_payload_disagreement(self):
        with self.items['verify', 24].open('r+b') as f:
            f.write(b'x')
        with self.assertRaisesRegex(ValueError, 'captures differ'):
            survey.inspect_only(self.root, True)
        with self.items['scan', 24].open('r+b') as f:
            f.write(b'x')
        with self.assertRaisesRegex(ValueError, 'survey digest'):
            survey.inspect_only(self.root, True)
        with self.items['verify', 22].open('r+b') as f:
            f.seek(1)
            f.write(b'x')
        with self.assertRaisesRegex(ValueError, 'disagreement'):
            survey.inspect_only(self.root)

    def test_refuse_invalid_survey(self):
        for key, value in (('reuse_authorized', True), ('writes', [1]), ('manifest', 'unverified')):
            self.manifest.write_text(json.dumps(dict(self.record, **{key: value})))
            with self.assertRaisesRegex(ValueError, 'identity'):
                survey.inspect_only(self.root)
        self.record['passes'][0][7]['lba'] += 1
        self.manifest.write_text(json.dumps(self.record))
        with self.assertRaisesRegex(ValueError, 'LBA'):
            survey.inspect_only(self.root)


if __name__ == '__main__':
    unittest.main()
