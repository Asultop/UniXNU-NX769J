#!/usr/bin/env python3
"""Exercise all 32 recovery positions on scaled synthetic ordinary files."""
import importlib.util
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location('recovery', HERE / 'recover-nx769j-data-clone.py')
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)
from test_nx769j_owner_snapshot import tables, nxsb
from nx769j_hfs_snapshot import win

PAGE = 4096
SIZE = 4 * PAGE


def save(root, label, data):
    (root / label).mkdir()
    (root / label / 'data.bin').write_bytes(data)


def vh(size):
    buf = bytearray(512)
    struct.pack_into('>IIII', buf, 0, 0x48580005, 0x80002000, 0, 1)
    struct.pack_into('>III', buf, 40, PAGE, size // PAGE, 12)
    buf[104:112] = bytes.fromhex(recovery.VOLUME)
    return buf


class Recovery(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.survey, self.var, self.owner = (self.root / name for name in ('survey', 'var', 'owner'))
        self.output = self.root / 'new.raw'
        for root in (self.survey, self.var, self.owner):
            root.mkdir()
        self.start_patch = lambda obj, key, val: self.enterContext(patch.object(obj, key, val))
        for obj, name, value in ((recovery, 'SECTORS', 4), (recovery, 'MIB', PAGE),
                                 (win, 'BLOCKS', 24), (win, 'BYTES', SIZE * 6), (win.disk, 'COUNT', 32)):
            self.start_patch(obj, name, value)
        primary, backup = tables()
        manifest = bytes([33]) * PAGE
        self.start_patch(recovery, 'GPT', recovery.sha(primary + backup))
        self.start_patch(recovery, 'MANIFEST', recovery.sha(manifest))
        head = nxsb()
        chunks = [bytearray(SIZE) for _ in range(32)]
        for i in range(31):
            chunks[i][2 * PAGE] = i + 1
        chunks[0][1024:1536] = chunks[5][-1024:-512] = vh(SIZE * 6)
        struct.pack_into('>I32xQQ', chunks[0], PAGE, 1, 2 * PAGE, PAGE)
        struct.pack_into('<IIQQQIIII', chunks[0], 2 * PAGE, 0x4a4e4c78, 0x12345678,
                         1024, 1536, PAGE, 512, 0, 512, 18)
        chunks[8][:PAGE] = head
        self.original = b''.join(chunks)
        self.start_patch(recovery, 'OWNER', recovery.sha(self.original[8 * SIZE:16 * SIZE]))
        self.start_patch(recovery, 'HFS', recovery.sha(self.original[:6 * SIZE]))
        identities = {recovery.FIRST: chunks[0][:PAGE], recovery.FIRST + 23: chunks[5][-PAGE:],
                      recovery.FIRST + 32: head}
        for root, phases in ((self.survey, ['before', 'scan', 'verify', 'backup']),
                             (self.var, ['before', 'after']), (self.owner, ['before', 'after'])):
            for phase in phases:
                save(root, phase + '-primary', primary)
                save(root, phase + '-backup', backup)
                if root != self.owner:
                    save(root, phase + '-root', manifest)
                if root == self.survey:
                    for lba, page in identities.items():
                        save(root, f'{phase}-{lba}', page)
                if root == self.var:
                    save(root, phase + '-owner', head)
                    save(root, phase + '-guard0', bytes(PAGE))
                    save(root, phase + '-guard1', chunks[6][:PAGE])
        save(self.owner, 'nxsb', head)
        rows = []
        for i, data in enumerate(chunks):
            if i < 6:
                save(self.var, f'chunk-{i}', data)
            if 8 <= i < 16:
                for phase in ('copy', 'verify'):
                    save(self.owner, f'{phase}-{i-8:02}', data)
            for phase in (('scan', 'verify') if i in (6, 7) or i >= 16 else ('backup',)):
                save(self.survey, f'{phase}-{i:02}', data)
            rows.append(dict(index=i, lba=recovery.FIRST + i * 4, sectors=4, sha256=recovery.sha(data),
                             nonzero_mib=[j for j in range(4) if any(data[j * PAGE:(j + 1) * PAGE])]))
        unknown = [rows[i] for i in (6, 7, *range(16, 32))]
        known = [rows[i] for i in (*range(6), *range(8, 16))]
        self.record = dict(lun=0, sector_bytes=PAGE, gpt=recovery.GPT, manifest=recovery.MANIFEST,
                           owner=recovery.OWNER, hfs=recovery.HFS, passes=[unknown, unknown, known],
                           writes=[], reuse_authorized=False)
        (self.survey / 'survey.json').write_text(json.dumps(self.record))
        meta = recovery.inspect_hfs(lambda at, n: self.original[at:at + n], recovery.VOLUME)
        var = dict(sha256=recovery.HFS, chunks=[r['sha256'] for r in rows[:6]], gpt=recovery.GPT,
                   manifest=recovery.MANIFEST, seed=recovery.SEED, writes=[], **meta)
        (self.var / 'snapshot.json').write_text(json.dumps(var))
        saved = dict(sha256=recovery.OWNER, chunks=[{k: row[k] for k in ('lba', 'sectors', 'sha256')}
                                                 for row in rows[8:16]])
        owner = dict(lun=0, first=recovery.FIRST + 32, sectors=32, sector_bytes=PAGE, nxsb0_xid=27567,
                     gpt_sha256=recovery.GPT, copies=[saved, saved], writes=[])
        (self.owner / 'snapshot.json').write_text(json.dumps(owner))

    def recover(self, **options):
        return recovery.recover(self.survey, self.var, self.owner, **options)

    def test_verify_and_rebuild(self):
        audit = self.recover()
        self.assertFalse(audit['readback_verified'])
        self.assertEqual(audit['sha256'], recovery.sha(self.original))
        self.assertEqual(len(audit['chunks']), 32)
        for label, start, end in recovery.RANGES:
            self.assertEqual(audit['sections'][label]['sha256'], recovery.sha(self.original[start * SIZE:end * SIZE]))
        report = self.root / 'audit.json'
        actual = self.recover(output=self.output, report=report, expected_sha256=audit['sha256'])
        self.assertEqual(self.output.read_bytes(), self.original)
        self.assertEqual(json.loads(report.read_text()), actual)
        self.assertTrue(actual['readback_verified'])
        self.assertEqual(actual['deployment'], 'blocked')
        self.assertFalse(actual['reuse_authorized'])
        self.assertFalse(actual['device_access'])

    def test_candidate_impact_and_hash(self):
        grown = bytearray(self.original)
        grown[1024:1536] = grown[-1024:-512] = vh(len(grown))
        grown[8 * SIZE] ^= 1
        candidate = self.root / 'grown.raw'
        candidate.write_bytes(grown)
        with self.assertRaisesRegex(ValueError, 'Expanded image digest'):
            self.recover(output=self.output, candidate=candidate)
        self.assertFalse(self.output.exists())
        result = self.recover(candidate=candidate, candidate_sha256=recovery.sha(grown))
        self.assertEqual([result['sections'][k]['changed_mib'] for k in ('hfsx', 'guard', 'owner_apfs', 'tail')],
                         [1, 0, 1, 1])
        self.assertFalse(result['reuse_authorized'])
        self.assertEqual(candidate.read_bytes(), grown)

    def test_independent_copies(self):
        for root, label in ((self.owner, 'verify-03'), (self.survey, 'backup-03'),
                            (self.survey, 'scan-06'), (self.survey, 'verify-31')):
            with self.subTest(label=label):
                path = root / label / 'data.bin'
                saved = path.read_bytes()
                path.write_bytes(saved[:-1] + bytes([saved[-1] ^ 1]))
                with self.assertRaisesRegex(ValueError, 'Copies differ'):
                    self.recover(output=self.output)
                self.assertFalse(self.output.exists())
                path.write_bytes(saved)

    def test_incomplete_coverage_and_bad_coordinates(self):
        for change in ('missing', 'duplicate', 'lba', 'extent', 'authorization'):
            record = json.loads(json.dumps(self.record))
            for group in record['passes'][:2]:
                if change == 'missing':
                    group.pop()
                elif change == 'duplicate':
                    group[1] = group[0]
                elif change == 'lba':
                    group[0]['lba'] += 1
                elif change == 'extent':
                    group[0]['nonzero_mib'] = []
                else:
                    record['reuse_authorized'] = True
            (self.survey / 'survey.json').write_text(json.dumps(record))
            with self.assertRaises(ValueError):
                self.recover(output=self.output)
            self.assertFalse(self.output.exists())

    def test_boundaries_and_cross_checks(self):
        for root, label in ((self.survey, 'backup-root'), (self.survey, 'verify-primary'),
                            (self.owner, 'after-backup'), (self.var, 'before-guard1'),
                            (self.survey, f'scan-{recovery.FIRST}')):
            path = root / label / 'data.bin'
            saved = path.read_bytes()
            path.write_bytes(bytes([saved[0] ^ 1]) + saved[1:])
            with self.assertRaises(ValueError):
                self.recover()
            path.write_bytes(saved)

    def test_no_overwrite_or_publication_after_failure(self):
        with self.assertRaisesRegex(ValueError, 'Original range digest'):
            self.recover(output=self.output, expected_sha256='0' * 64)
        with patch.object(recovery, 'readback', side_effect=ValueError('readback failed')):
            with self.assertRaisesRegex(ValueError, 'readback failed'):
                self.recover(output=self.output)
        self.assertFalse(self.output.exists())
        self.output.write_bytes(b'keep')
        for target in (self.output, self.var / 'other.raw', self.root / 'disk0'):
            with self.assertRaises(ValueError):
                self.recover(output=target)
        self.assertEqual(self.output.read_bytes(), b'keep')

    def test_aliased_evidence(self):
        path = self.survey / 'verify-16/data.bin'
        path.unlink()
        os.link(self.survey / 'scan-16/data.bin', path)
        with self.assertRaisesRegex(ValueError, 'Aliased'):
            self.recover()


if __name__ == '__main__':
    unittest.main()
