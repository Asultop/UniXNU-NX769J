"""Synthetic power-loss and negative checks for the read-only LS pair audit."""
from hashlib import sha256
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_display_widget_archive as audit

PAGE, BLOCKS = audit.PAGE, audit.BLOCKS
MAIN, SYSTEM = audit.STORES[0][0], audit.STORES[1][0]
PRIOR = tuple(spec[0] for spec in audit.STORES[2:])


def digest(data):
    return sha256(data).hexdigest()


def put_fork(row, pos, size, spans):
    struct.pack_into('>QII', row, pos, size, 0, sum(n for _, n in spans))
    for i, (start, count) in enumerate(spans):
        struct.pack_into('>II', row, pos + 16 + i * 8, start, count)


def checksum(page):
    page[36:40] = bytes(4)
    result = 0
    for b in page[:44]:
        result = ((result << 8) ^ (result + b)) & 0xffffffff
    struct.pack_into('<I', page, 36, result ^ 0xffffffff)


class Fixture:
    """A catalog header and leaf, two active stores and two historical archives."""
    def __init__(self):
        self.log, self.info = bytearray(PAGE), bytearray(PAGE)
        struct.pack_into('>I32xQQ', self.info, 0, 1, 26 * PAGE, 2048 * PAGE)
        struct.pack_into('<IIQQQIII', self.log, 0, 0x4a4e4c78, 0x12345678,
                         4096, 4096, 2048 * PAGE, 98304, 0, 512)
        checksum(self.log)
        self.header = bytearray(512)
        struct.pack_into('>4sI4sII', self.header, 0, b'HX\0\5', 0x2100, b'HFSJ', 25, 3881100154)
        struct.pack_into('>II', self.header, 40, PAGE, BLOCKS)
        self.header[104:112] = bytes.fromhex('145e162485db3cbd')
        put_fork(self.header, 112, 128 * PAGE, ((1, 24), (4755, 104)))
        put_fork(self.header, 272, 2 * PAGE, ((5000, 2),))
        self.alternate = self.header[:]
        struct.pack_into('>I', self.alternate, 4, 0x2000)  # the alternate may lag
        self.bitmap = bytearray(b'\xff' * (128 * PAGE))
        self.locations = dict(zip((MAIN, SYSTEM, *PRIOR), (9100, 9200, 9300, 9400)))
        self.data = {a: bytearray([65 + i]) * PAGE for i, a in enumerate(self.locations.values())}
        self.specs = tuple((fid, 42, ((block, 1),), digest(self.data[block][:42]))
                           for fid, block in self.locations.items())
        self.calls = []
        self.directory(MAIN, SYSTEM, None, None)
        self.pins = dict(STORES=self.specs, CATALOG=digest(self.tree),
                         PRIMARY=digest(self.header), ALTERNATE=digest(self.alternate),
                         JOURNAL_MAP=digest(self.info + self.log + self.bitmap))

    def directory(self, *slots, wrong_parent=False, bad_thread=False, wrong_mode=False,
                  wrong_range=False, shared=False, missing_archive=False):
        rows = []

        def add(fid, parent, name, kind):
            encoded = name.encode('utf-16be')
            row = bytearray(88 if kind == 1 else 248)
            struct.pack_into('>H6xI', row, 0, kind, fid)
            mode = (0o40711 if fid == 53 else 0o40755) if kind == 1 else 0o100660
            if wrong_mode and fid == MAIN:
                mode = 0o120660
            struct.pack_into('>IIHHI', row, 32, 501, 501, 0, mode, 2 if shared and fid == MAIN else 1)
            if kind == 2:
                location = self.locations.get(fid, 9900)
                put_fork(row, 88, 42, ((location + int(wrong_range and fid == SYSTEM), 1),))
            rows.append((parent, encoded, row))
            thread = struct.pack('>HHIH', kind + 2, 0, parent + int(bad_thread and fid == MAIN),
                                 len(encoded) // 2) + encoded
            rows.append((fid, b'', thread))

        add(2, 1, 'volume', 1)
        parent = 2
        for fid, name in audit.CHAIN:
            add(fid, parent + int(wrong_parent and fid == 6728), name or 'opaque', 1)
            parent = fid
        for fid, name in zip(slots + PRIOR, audit.NAMES + audit.HISTORY):
            if missing_archive and fid == PRIOR[1]:
                continue
            if fid is not None:
                add(fid, 6732, name, 2)
        self.tree = bytearray(2 * PAGE)
        self.tree[8] = 1
        self.tree[51] = 0xbc
        struct.pack_into('>IIIH2xI', self.tree, 20, len(rows), 1, 1, PAGE, 2)
        struct.pack_into('>BBH', self.tree, PAGE + 8, 0xff, 1, len(rows))
        pos = 14
        for i, (parent, name, value) in enumerate(sorted(rows)):
            entry = struct.pack('>HIH', len(name) + 6, parent, len(name) // 2) + name + value
            struct.pack_into('>H', self.tree, 2 * PAGE - 2 * (i + 1), pos)
            self.tree[PAGE + pos:PAGE + pos + len(entry)] = entry
            pos += len(entry)
        assert pos < PAGE - 2 * (len(rows) + 1)
        struct.pack_into('>H', self.tree, 2 * PAGE - 2 * (len(rows) + 1), pos)

    def read(self, start, count):
        self.calls.append((start, count))
        if start == 0:
            return bytes(1024) + self.header + bytes(PAGE - 1536)
        if start == BLOCKS - 1:
            return bytes(PAGE - 1024) + self.alternate + bytes(512)
        if start in self.data:
            return bytes(self.data[start])
        result = {25: self.info, 26: self.log, 1: self.bitmap[:24 * PAGE],
                  4755: self.bitmap[24 * PAGE:], 5000: self.tree}[start]
        assert len(result) == count * PAGE
        return bytes(result)

    def run(self):
        with patch.multiple(audit, **self.pins):
            return audit.inspect(self.read)


class ArchiveAudit(unittest.TestCase):
    def test_closed_states_never_authorize_writes(self):
        table = {
            (MAIN, SYSTEM, None, None): 'pinned_pair',
            (None, SYSTEM, MAIN, None): 'interrupted_after_main',
            (MAIN, None, None, SYSTEM): 'conflicting_names',
            (None, None, MAIN, SYSTEM): 'both_archived',
            (60001, None, MAIN, SYSTEM): 'partial_replacement',
            (60001, 60002, MAIN, SYSTEM): 'replacements_present',
            (60001, 60002, None, None): 'changed_or_missing',
            (MAIN, SYSTEM, 60000, None): 'conflicting_names',
            (None, None, None, None): 'changed_or_missing',
        }
        for slots, state in table.items():
            with self.subTest(state=state):
                fixture = Fixture()
                fixture.directory(*slots)
                result = fixture.run()
                self.assertEqual(result['state'], state)
                self.assertEqual(result['offline_preconditions_met'], state == 'pinned_pair')
                self.assertFalse(result['authorizes_write'] or result['journal_replayed'])
                self.assertNotIn((9900, 1), fixture.calls)

    def test_replay_precedes_any_name_inference(self):
        f = Fixture()
        f.directory(None, SYSTEM, MAIN, None)
        struct.pack_into('<Q', f.log, 16, 8192)
        checksum(f.log)
        self.assertEqual(f.run()['state'], 'journal_replay_required')
        self.assertEqual(f.calls, [(0, 1), (BLOCKS - 1, 1), (25, 1), (26, 1)])
        f = Fixture()
        f.header[6] &= ~1
        self.assertEqual(f.run()['state'], 'unclean_snapshot')
        self.assertNotIn((5000, 2), f.calls)

    def test_reject_corrupt_metadata_and_torn_stores(self):
        for field, pos in (('header', 0), ('header', 44), ('alternate', 16),
                           ('info', 36), ('log', 36), ('bitmap', 9100 // 8),
                           ('tree', PAGE + 8), ('tree', 51), ('tree', 2 * PAGE - 2),
                           (9100, 0), (9200, 41), (9300, 0), (9400, 41)):
            f = Fixture()
            buf = f.data[field] if isinstance(field, int) else getattr(f, field)
            buf[pos] = 0 if field == 'bitmap' else buf[pos] ^ 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                f.run()
        for change in ('wrong_parent', 'bad_thread', 'wrong_mode', 'wrong_range', 'shared', 'missing_archive'):
            f = Fixture()
            f.directory(MAIN, SYSTEM, None, None, **{change: True})
            with self.subTest(change=change), self.assertRaises(ValueError):
                f.run()
        for slots in ((MAIN, MAIN, None, None), (SYSTEM, MAIN, None, None)):
            f = Fixture()
            f.directory(*slots)
            with self.assertRaises(ValueError):
                f.run()

    def test_valid_different_context_does_not_qualify(self):
        f = Fixture()
        f.header[68] ^= 1
        result = f.run()
        self.assertEqual(result['state'], 'pinned_pair_changed_context')
        self.assertFalse(result['offline_preconditions_met'])

    def test_overlaps_and_damaged_leaf_links_stop_before_content(self):
        for kind in ('journal', 'store', 'cycle', 'premature_end'):
            f = Fixture()
            if kind == 'journal':
                put_fork(f.header, 192, PAGE, ((28, 1),))
            elif kind == 'store':
                put_fork(f.header, 192, PAGE, ((9100, 1),))
            elif kind == 'cycle':
                struct.pack_into('>I', f.tree, PAGE, 1)
            else:
                struct.pack_into('>I', f.tree, 28, 0)
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                f.run()
            self.assertFalse(set(f.data) & {first for first, _ in f.calls})

    def test_refuse_wrong_image_or_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            raw = path / 'backup.raw'
            raw.write_bytes(b'not a disk')
            (path / 'delta.json').write_text('{}', encoding='utf-8')
            with self.assertRaises(ValueError):
                audit.audit(image=raw)
            with self.assertRaises(ValueError):
                audit.audit(plan=path, rollback=path)
            with self.assertRaises(ValueError):
                audit.audit(image=path)
            self.assertEqual(raw.read_bytes(), b'not a disk')

    @unittest.skipUnless(os.getenv('NX769J_WIDGET_LS_PLAN') and os.getenv('NX769J_WIDGET_LS_ROLLBACK'),
                         'requires the R315 plan and R295 rollback')
    def test_saved_ranges(self):
        result = audit.audit(plan=Path(os.environ['NX769J_WIDGET_LS_PLAN']),
                             rollback=Path(os.environ['NX769J_WIDGET_LS_ROLLBACK']))
        self.assertEqual(result['state'], 'pinned_pair')
        self.assertEqual(result['verified_original_ids'], [53739, 43754])
        self.assertEqual(result['verified_historical_ids'], list(PRIOR))
        self.assertLess(result['bytes_read'], 64 << 20)
        self.assertEqual(result['delta_rows_checked'], 14)


if __name__ == '__main__':
    unittest.main()
