"""In-memory tests for HFSX endpoint accounting and older catalog classification."""
from hashlib import sha256
import json
import struct
import unittest
from unittest.mock import patch

if __package__:
    from . import nx769j_hfs_usage as audit
    from .test_nx769j_display_widget_archive import Fixture, checksum, put_fork
else:
    import nx769j_hfs_usage as audit
    from test_nx769j_display_widget_archive import Fixture, checksum, put_fork


def sample(index, free, bits):
    return dict(sha256=str(index), run='run' + str(index), free=free, files=40+index,
                folders=50+index, write_count=index, journal_sequence=index, metadata_sha256='same'), bits


def catalog(active=False):
    values = []

    def add(fid, parent, name, block=None, flags=0, locked=0):
        kind = 2 if block else 1
        encoded = name.encode('utf-16-be')
        row = bytearray(248 if block else 88)
        struct.pack_into('>HH4xI', row, 0, kind, locked, fid)
        struct.pack_into('>H', row, 40, flags)
        if block:
            put_fork(row, 88, audit.PAGE, ((block, 1),))
        values.append(((parent, encoded), row))
        values.append(((fid, b''), struct.pack('>H2xIH', kind+2, parent, len(encoded)//2)+encoded))

    add(2, 1, 'root')
    add(10, 2, 'dirs_cleaner')
    add(11, 10, 'secret-temporary-name')
    add(12, 11, 'com.apple.audiomxd')
    add(13, 12, 'Cache')
    add(14, 13, 'hidden-model.ir', 203, flags=2, locked=1)
    add(15, 10, 'empty')
    add(16, 15, 'com.apple.audiomxd')
    add(17, 16, 'Cache')
    add(18, 2, 'mobile')
    add(19, 18, 'tmp')
    add(20, 2, 'db')
    add(21, 20, 'diagnostics')
    add(22, 21, 'Persist')
    add(23, 22, 'private-log-name.tracev3', audit.BLOCKS-3)
    if active:
        add(24, 19, 'com.apple.audiomxd')
        add(25, 24, 'Cache')
        add(26, 25, 'private-cached-file.ir', 305)
    return values


def tiny_tree(*, overlap=False, incorrect_count=False):
    rows = catalog(True)
    page = audit.PAGE
    tree = bytearray(page * 3)
    tree[8], tree[51] = 1, 0xbc
    struct.pack_into('>HII', tree, 14, 2, 1, len(rows))
    struct.pack_into('>H2xI', tree, 32, page, 3)
    for (parent, name), value in rows:
        if not name:
            continue
        kind, fid = audit.hfs.u16(value, 0), audit.hfs.u32(value, 8)
        if kind == 1:
            count = sum(1 for (owner, child), _ in rows if owner == fid and child)
            struct.pack_into('>I', value, 4, 0 if incorrect_count and fid == 25 else count)
        else:
            struct.pack_into('>HI', value, 42, 0o100600, 1)
            if overlap and fid == 26:
                put_fork(value, 88, page, ((203, 1),))
    for i, items in ((1, [((1, b''), struct.pack('>I', 2))]), (2, sorted(rows))):
        begin = i * page
        struct.pack_into('>BBH', tree, begin+8, 0 if i == 1 else 255, 3-i, len(items))
        offset = 14
        for j, ((parent, name), row) in enumerate(items):
            key = struct.pack('>HIH', 6+len(name), parent, len(name)//2) + name
            struct.pack_into('>H', tree, begin+page-2*j-2, offset)
            tree[begin+offset:begin+offset+len(key)+len(row)] = key + row
            offset += len(key) + len(row)
        assert offset < page-2*len(items)-2
        struct.pack_into('>H', tree, begin+page-2*len(items)-2, offset)
    return bytes(tree)


class HfsUsage(unittest.TestCase):
    def test_targeted_catalog_lookups(self):
        tree = tiny_tree()
        report = audit.cache_probe(tree, 11)
        self.assertEqual((report['active_nodes'], report['distinct_nodes']), (3, 3))
        self.assertEqual(report['active']['tmp_cnid'], 19)
        self.assertEqual(report['rotated']['tmp_cnid'], 11)
        self.assertNotEqual(report['active']['allocation_sha256'], report['rotated']['allocation_sha256'])
        self.assertNotIn('private', json.dumps(report))
        self.assertNotIn('secret', json.dumps(report))
        with self.assertRaisesRegex(ValueError, 'not rotated'):
            audit.cache_probe(tree, 19)
        with self.assertRaisesRegex(ValueError, 'Overlapping'):
            audit.cache_probe(tiny_tree(overlap=True), 11)
        with self.assertRaisesRegex(ValueError, 'valence'):
            audit.cache_probe(tiny_tree(incorrect_count=True), 11)
        bad_index = bytearray(tree)
        struct.pack_into('>I', bad_index, audit.PAGE + 22, 3)
        with self.assertRaisesRegex(ValueError, 'Invalid catalog node'):
            audit.cache_probe(bytes(bad_index), 11)

    def test_metadata_only_last(self):
        points = [sample(1, 800, 0), sample(2, 600, 1)]
        with patch.object(audit, 'metadata', side_effect=points), patch.object(audit, 'read', return_value=b''), \
             patch.object(audit, 'console', return_value={}) as decode:
            result = audit.analyze([audit.Path('one'), audit.Path('two')], checkpoint_only=True)
        self.assertEqual(decode.call_count, 1)
        self.assertFalse(result['checkpoints'][1]['mount_checked'])
        self.assertEqual(result['net_blocks'], 200)

    def test_sampled_changes_are_already_in_total(self):
        high = 1 << (16 * audit.PAGE - 1 - 203)
        last = 1 << 2
        items = [sample(1, 500, high|last), sample(2, 450, 1), sample(3, 460, 1)]
        values, labels = audit.classify(catalog(), 2, 12)
        report = audit.compare(items, labels)
        self.assertEqual(report['net_blocks'], 40)
        self.assertEqual(report['net_mib'], 40 / 256)
        change = report['intervals'][0]
        self.assertEqual((change['sampled_set'], change['sampled_cleared'], change['outside_sample_net']),
                         (1, 2, 51))
        self.assertEqual(change['cleared_overlap_with_older_inline_extents_only'],
                         dict(audio_cache=1, diagnostics_trace=1))
        self.assertEqual(report['intervals'][1]['net_blocks'], -10)
        self.assertEqual((values['rotated_cache_dirs'], values['rotated_empty_caches'], values['audio_ir_files']),
                         (2, 1, 1))
        self.assertEqual((values['rotated_bsd_flags'], values['rotated_locked_files']), (1, 1))
        for private in ('secret-temporary-name', 'hidden-model', 'private-log-name'):
            self.assertNotIn(private, json.dumps([report, values]))

    def test_duplicate_or_reversed_evidence(self):
        a, b = sample(1, 500, 0), sample(2, 480, 0)
        for sequence in ([a], [a, b, a], [a, a], [b, a]):
            with self.assertRaises(ValueError):
                audit.compare(sequence)
        with patch.object(audit, 'reference', return_value=(b[0], {})), \
             patch.object(audit, 'metadata', side_effect=[a, b]), \
             patch.object(audit, 'console', return_value={}), patch.object(audit, 'read', return_value=b''):
            with self.assertRaisesRegex(ValueError, 'predate'):
                audit.analyze([audit.Path('a'), audit.Path('b')], audit.Path('newer'))

    def test_invalid_catalog(self):
        rows = catalog()
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            audit.classify(rows + [rows[2]], 2, 12)
        with self.assertRaisesRegex(ValueError, 'counts'):
            audit.classify(rows[:-1], 2, 12)
        with self.assertRaisesRegex(ValueError, 'thread'):
            audit.classify(rows + [rows[3]], 2, 12)
        put_fork(rows[-2][1], 88, audit.PAGE, ((203, 1),))
        with self.assertRaisesRegex(ValueError, 'Overlapping'):
            audit.classify(rows, 2, 12)

    def test_stamped_rows_and_echoes(self):
        mount = b'NX769J HFSX statfs bsize=4096 blocks=4194304 free=17 avail=17\n'
        event = b'NX769J exit pid=14 name=dirs_cleaner status=0x0 reason=0/0x0\n'
        raw = b'[   34.100]: '+mount+mount+b'[   48.200]: '+event+event
        self.assertEqual(audit.console(raw, 17)['cleaner_exits'], [dict(pid=14, status=0)])
        for capture in (raw+raw, event+mount, raw.replace(b'free=17', b'free=18')):
            with self.assertRaisesRegex(ValueError, 'mount'):
                audit.console(capture, 17)

    def test_raw_header_and_receipt(self):
        f = Fixture()
        struct.pack_into('>I', f.header, 48, 730)
        struct.pack_into('<I', f.log, 40, audit.PAGE)
        checksum(f.log)
        parts = (f.read(0, 1), f.bitmap[:audit.PAGE], f.info, f.log,
                 f.bitmap[-audit.PAGE:], f.read(audit.BLOCKS-1, 1))
        blob = b''.join(parts)
        receipt = dict(clean=True, free=730, files=0, folders=0, blocks=audit.BLOCKS,
                       sector=audit.PAGE, write_count=0, modified_hfs=0, journal_sequence=0,
                       bytes=len(blob), sha256=sha256(blob).hexdigest())
        info, _ = audit.decode(blob, receipt)
        self.assertEqual(info['catalog_lun0'], [(audit.FIRST+5000, 2)])
        for key in ('sha256', 'write_count', 'free', 'journal_sequence', 'clean'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit.decode(blob, {**receipt, key: -1})
        for offset in (1024, 1024+104, 3*audit.PAGE+36, len(blob)-1024):
            damaged = bytearray(blob)
            damaged[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                audit.decode(bytes(damaged), dict(receipt, sha256=sha256(damaged).hexdigest()))


if __name__ == '__main__':
    unittest.main()
