"""Compact host fixtures for the historical SHNGDATA recovery tool."""
from contextlib import redirect_stderr, redirect_stdout
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import nx769j_hfs_legacy as legacy

PAGE = legacy.PAGE
EMPTY = bytes(PAGE)
CHUNK = 8 * PAGE
SIZE = 8 * CHUNK


def superblock(magic, xid):
    page = bytearray(PAGE)
    struct.pack_into('<Q', page, 16, xid)
    page[32:36] = magic
    if magic == b'NXSB':
        struct.pack_into('<IQ', page, 36, PAGE, SIZE // PAGE)
        page[72:88] = legacy.CONTAINER.bytes
    else:
        page[240:256] = legacy.VOLUME.bytes
    struct.pack_into('<Q', page, 0, legacy.fletcher64(page[8:]))
    return bytes(page)


def image(pages):
    return b''.join(pages.get(i, EMPTY) for i in range(SIZE // PAGE))


class LegacyRecovery(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.evidence = self.root / 'evidence'
        self.evidence.mkdir()
        seed = {0: superblock(b'NXSB', 10), 1: superblock(b'APSB', 10), 4: b'A' * PAGE,
                8: b'B' * PAGE, 12: b'C' * PAGE, 47: b'D' * PAGE, 62: b'E' * PAGE}
        # A marked zero must replace a nonzero seed page. An unset bit keeps it.
        changed = {0: superblock(b'NXSB', 14), 1: superblock(b'APSB', 14), 4: EMPTY,
                   63: b'F' * PAGE}
        self.merged = image(seed | changed)
        ident = hashlib.sha256(b'SHNGSEED2' + struct.pack('<Q', SIZE))
        for i, data in seed.items():
            ident.update(struct.pack('<Q', i) + data)
        self.packed = (struct.pack('<8sIIQQ', b'DBRDISK1', 1, PAGE, SIZE, len(seed))
                       + b''.join(struct.pack('<QQ', i * PAGE, PAGE) for i in seed)
                       + b''.join(seed.values()))
        header = bytearray(PAGE)
        struct.pack_into('<8sIIQ32sI', header, 0, b'SHNGDATA', 1, 64, SIZE // PAGE,
                         ident.digest(), 1)
        struct.pack_into('<I', header, 60, zlib.crc32(header[:60]))
        bitmap = sum(1 << i for i in changed).to_bytes(PAGE, 'little')
        metadata = bytes(header) + bitmap
        self.compact = metadata + b''.join(changed.values())
        self.overlay = metadata + image(changed)
        self.tail = bytes(6 * CHUNK - len(metadata)) + self.overlay + bytes(2 * CHUNK)
        for name in legacy.DBRS:
            (self.evidence / name).write_bytes(self.packed)
        (self.evidence / 'overlay.bin').write_bytes(self.compact)
        data = legacy.FIRST + 22 * CHUNK // PAGE
        self.enterContext(patch.multiple(
            legacy, PAGE=PAGE, CHUNK=CHUNK, SIZE=SIZE, COUNT=SIZE // PAGE, BLOCKS=2,
            MARKED=len(changed), METADATA=data-2, DATA=data, SEED_PAGES=len(seed),
            PACKED_SIZE=len(self.packed), PACKED=legacy.sha(self.packed), SEED=ident.hexdigest(),
            RAW=legacy.sha(image(seed)), MERGED=legacy.sha(self.merged),
            COMPACT=legacy.sha(self.compact), OVERLAY=legacy.sha(self.overlay),
            TAIL=legacy.sha(self.tail), GUARD=legacy.sha(bytes(2 * CHUNK)), ZERO=bytes(2 * PAGE)))

    def survey_files(self):
        root = self.root / 'survey'
        root.mkdir()
        rows = []
        for i in (6, 7, *range(16, 32)):
            data = bytes(CHUNK) if i < 16 else self.tail[(i-16)*CHUNK:(i-15)*CHUNK]
            for phase in ('scan', 'verify'):
                directory = root / f'{phase}-{i:02d}'
                directory.mkdir()
                (directory / 'data.bin').write_bytes(data)
            rows.append(dict(index=i, lba=legacy.FIRST+i*(CHUNK//PAGE),
                             sectors=CHUNK//PAGE, sha256=legacy.sha(data)))
        backup = [dict(index=i) for i in (*range(6), *range(8, 16))]
        report = dict(lun=0, sector_bytes=PAGE, gpt=legacy.survey.GPT,
                      owner=legacy.survey.OWNER, manifest=legacy.survey.hfs.MANIFEST,
                      reuse_authorized=False, writes=[], passes=[rows, rows, backup])
        (root / 'survey.json').write_text(json.dumps(report))
        rollback = self.root / 'rollback.raw'
        rollback.write_bytes(bytes(16 * CHUNK) + self.tail)
        return root, rollback

    def test_read_only_cli_and_explicit_sources(self):
        with redirect_stderr(io.StringIO()):
            for args in ([], ['--evidence', str(self.evidence), '--boot-dir', 'b'],
                         ['--boot-dir', 'b'], ['--evidence', str(self.evidence), '--export', 'gzip']):
                with self.subTest(args=args), self.assertRaises(SystemExit):
                    legacy.main(args)
        with patch.object(legacy, 'save', side_effect=AssertionError('output requested')), \
                patch.object(legacy.survey, 'geometry', side_effect=AssertionError('board path')), \
                redirect_stdout(io.StringIO()) as out:
            legacy.main(['--evidence', str(self.evidence)])
        row = json.loads(out.getvalue())
        self.assertEqual(row['merged_sha256'], legacy.sha(self.merged))
        self.assertEqual((row['present_pages'], row['seed_backed_pages']), (4, 60))
        self.assertEqual((row['original']['xid'], row['merged']['xid']), (10, 14))
        self.assertEqual(row['page_indexes'], [0, 1, 4, 63])
        self.assertFalse(row['device_access'] or row['device_writes'] or row['standalone_fsck']
                         or row['reuse_authorized'] or row['survey_receipts'])
        self.assertEqual(list(self.root.iterdir()), [self.evidence])

    def test_small_exports_and_exact_readback(self):
        for kind in (['gzip', 'sparse'] if os.name == 'posix' else ['gzip']):
            dest = self.root / kind
            row = legacy.recover(evidence=self.evidence, out=dest, kind=kind)
            data = (dest / row['export']['name']).read_bytes()
            self.assertEqual(gzip.decompress(data) if kind == 'gzip' else data, self.merged)
            self.assertEqual(row['export']['readback_sha256'], legacy.sha(self.merged))
            self.assertEqual(json.loads((dest / 'receipt.json').read_bytes()), row)
            with self.assertRaises(ValueError):
                legacy.recover(evidence=self.evidence, out=dest, kind=kind)
            with self.assertRaises(FileExistsError):
                legacy.export({}, dest / row['export']['name'], kind, 'wrong', SIZE)
        dest = self.root / 'compact'
        legacy.recover(evidence=self.evidence, out=dest)
        self.assertEqual(legacy.recover(evidence=dest)['merged_sha256'], legacy.MERGED)
        self.assertEqual({p.name for p in dest.iterdir()}, {*legacy.DBRS, 'overlay.bin', 'receipt.json'})

    def test_guard_tail_and_rollback(self):
        survey, rb = self.survey_files()
        row = legacy.recover(evidence=self.evidence, survey_dir=survey, rollback=rb)
        receipt, = row['survey_receipts']
        self.assertEqual((receipt['copies'], receipt['bytes_per_copy']), (3, 18 * CHUNK))
        self.assertEqual(receipt['tail_sha256'], legacy.sha(self.tail))
        self.assertEqual(receipt['raw_overlay_sha256'], legacy.sha(self.overlay))
        with patch.object(legacy, 'read_survey', return_value=(self.compact[:-1], receipt)):
            with self.assertRaisesRegex(ValueError, 'compact overlay differs'):
                legacy.recover(evidence=self.evidence, survey_dir=survey)
        with rb.open('r+b') as f:
            f.seek(30 * CHUNK)
            f.write(b'x')
        with self.assertRaisesRegex(ValueError, 'rollback differs'):
            legacy.read_survey(survey, rb)
        self.assertEqual(legacy.read_survey(survey)[1]['copies'], 2)
        with (survey / 'scan-29/data.bin').open('r+b') as f:
            f.write(b'x')
        with self.assertRaisesRegex(ValueError, 'scan and verify differ'):
            legacy.recover(evidence=self.evidence, survey_dir=survey)

    def test_guard_not_reusable_or_interchangeable(self):
        survey, _ = self.survey_files()
        receipt = survey / 'survey.json'
        report = json.loads(receipt.read_bytes())
        for k, wrong in [('gpt', ''), ('owner', 'other'), ('writes', ['x']), ('reuse_authorized', True)]:
            receipt.write_text(json.dumps({**report, k: wrong}))
            with self.subTest(key=k), self.assertRaisesRegex(ValueError, 'survey identity'):
                legacy.read_survey(survey)
        receipt.write_text(json.dumps(report))
        for part in ('scan', 'verify'):
            with (survey / (part+'-06/data.bin')).open('r+b') as f:
                f.write(b'x')
        with self.assertRaisesRegex(ValueError, 'nonzero guard'):
            legacy.read_survey(survey)

    def test_damaged_extent_or_seed(self):
        for off, value in ((8, 2), (12, 2048), (16, PAGE), (24, 8), (32, 1), (40, 0),
                           (48, 0), (56, PAGE-1), (64, SIZE), (72, 1 << 41)):
            damaged = bytearray(self.packed)
            struct.pack_into('<I' if off < 16 else '<Q', damaged, off, value)
            with self.subTest(off=off), self.assertRaises(ValueError):
                legacy.decode(damaged)
        for bad in (self.packed[:-1], self.packed+b'x', self.packed[:-1]+b'!'):
            with self.assertRaises(ValueError):
                legacy.decode(bad)
        (self.evidence / legacy.DBRS[1]).write_bytes(self.packed[:-1]+b'!')
        dest = self.root / 'must-not-exist'
        with self.assertRaisesRegex(ValueError, 'DBRs differ'):
            legacy.recover(evidence=self.evidence, out=dest)
        self.assertFalse(dest.exists())

    def test_wrong_overlay_or_apfs(self):
        for i in (0, 8, 12, 16, 24, 55, 56, 60, 64, PAGE, PAGE+7, PAGE+8):
            metadata = bytearray(self.compact[:2*PAGE])
            metadata[i] ^= 1
            if i < 60:
                struct.pack_into('<I', metadata, 60, zlib.crc32(metadata[:60]))
            with self.subTest(offset=i), self.assertRaises(ValueError):
                legacy.indices(metadata)
        for damaged in (self.compact[:-1], self.compact+b'x', self.compact[:-1]+b'x'):
            with self.assertRaises(ValueError):
                legacy.unpack_overlay(damaged)
        with patch.object(legacy, 'OVERLAY', '0'*64), self.assertRaisesRegex(ValueError, 'full overlay'):
            legacy.unpack_overlay(self.compact)
        for i in (0, 1):
            pages = legacy.decode(self.packed)
            pages[i] = pages[i][:-1] + b'x'
            with self.assertRaises(ValueError):
                legacy.inspect_seed(pages)

    def test_reject_aliases_and_bad_boundaries(self):
        for out in (self.evidence, self.evidence/'new', self.root/'..'/'other'):
            with self.subTest(out=out), self.assertRaises(ValueError):
                legacy.recover(evidence=self.evidence, out=out)
        with self.assertRaises(ValueError):
            legacy.recover(evidence=self.evidence, rollback=self.root/'x')
        with self.assertRaisesRegex(ValueError, 'short read'):
            legacy.read_exact(io.BytesIO(b'ab'), 3)
        for pages, size in (({-1: EMPTY}, PAGE), ({1: EMPTY}, PAGE), ({0: b'x'}, PAGE),
                            ({0: EMPTY}, 1), ({}, SIZE+PAGE)):
            with self.assertRaises(ValueError):
                legacy.emit(pages, size)
        with self.assertRaises(OSError):
            legacy.ReadOnly(b'input').write(b'!')
        if os.name == 'posix':
            source = self.root / 'linked'
            source.symlink_to(self.evidence, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, 'linked path'):
                legacy.recover(evidence=source)
            with self.assertRaisesRegex(ValueError, 'linked path'):
                legacy.recover(evidence=self.evidence, out=source/'new')

    def test_duplicate_filenames_are_not_two_sources(self):
        p, q = [self.evidence / name for name in legacy.DBRS]
        q.unlink()
        os.link(p, q)
        with self.assertRaisesRegex(ValueError, 'aliased seed'):
            legacy.recover(evidence=self.evidence)


if __name__ == '__main__':
    unittest.main()
