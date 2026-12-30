"""Use synthetic files only. No device, mount or journal replay."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import nx769j_snapshot_consistency as audit
    from .test_nx769j_owner_snapshot import tables, nxsb
else:
    import nx769j_snapshot_consistency as audit
    from test_nx769j_owner_snapshot import tables, nxsb


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Consistency(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.paths = [self.root/name for name in audit.ROLES]
        p = audit.PAGE
        self.data = bytearray(p*24)
        for at, free in ((1024, 9), (len(self.data)-1024, 12)):
            struct.pack_into('>IIII', self.data, at, 0x48580005, 0x80002000, 0, 2)
            struct.pack_into('>III', self.data, at+40, p, 24, free)
            self.data[at+104:at+112] = bytes.fromhex(audit.pins.VOLUME)
        struct.pack_into('>I32xQQ', self.data, 2*p, 1, 3*p, 4*p)
        struct.pack_into('<IIQQQIIII', self.data, 3*p, 0x4a4e4c78, 0x12345678,
                         2*p, p, 4*p, 0, 0, p, 123)
        a, b = tables()
        self.pages = dict(primary=a, backup=b, root=b'R'*p, owner=nxsb(),
                          guard0=bytes(p), guard1=bytes(p))
        for context in (patch.multiple(audit, CHUNK=p*4, STEP=p*2),
                        patch.multiple(audit.hfs.win, BYTES=p*24, BLOCKS=24),
                        patch.multiple(audit.pins, GPT=digest(a+b), ROOT=digest(self.pages['root']))):
            context.start()
            self.addCleanup(context.stop)
        for path in self.paths:
            path.mkdir()
            for phase in ('before', 'after'):
                for name, data in self.pages.items():
                    directory = path/f'{phase}-{name}'
                    directory.mkdir()
                    (directory/'data.bin').write_bytes(data)
            self.make(path)

    def make(self, path, offsets=()):
        data = self.data.copy()
        for off in offsets:
            data[off] ^= 1
        chunks = []
        for i in range(6):
            part = data[i*audit.CHUNK:(i+1)*audit.CHUNK]
            directory = path/f'chunk-{i}'
            directory.mkdir(exist_ok=True)
            (directory/'data.bin').write_bytes(part)
            chunks.append(digest(part))
        (path/'clone.raw.gz').write_bytes(gzip.compress(data))
        report = dict(sha256=digest(data), chunks=chunks, gpt=audit.pins.GPT,
                      manifest=audit.pins.ROOT, seed=audit.pins.SEED, writes=[],
                      **audit.hfs.inspect(lambda off, n: data[off:off+n], audit.pins.VOLUME))
        (path/'snapshot.json').write_text(json.dumps(report))

    def check(self, want, code):
        result = audit.compare(*self.paths)
        self.assertEqual((result['classification'], result['exit_code']), (want, code), result)
        self.assertEqual(result['consistent'], code == 0)
        encoded = json.dumps(result)
        for private in (str(self.root), audit.pins.VOLUME, audit.pins.GPT, digest(self.data)):
            self.assertNotIn(private, encoded)
        return result['captures']

    def test_equal_with_pending_journal_and_different_header_counters(self):
        rows = self.check('all_equal', 0)
        self.assertTrue(all(x['chunks_checked']==6 and x['journal_pending'] for x in rows.values()))

    def test_no_majority_acceptance(self):
        offsets = [77, 78, audit.CHUNK+70]
        self.make(self.paths[1], offsets)
        first = self.check('first_only_divergence', 1)['first']
        self.assertEqual(first['changed_chunks'], [0, 1])
        self.assertEqual(first['changed_4k_blocks'], 2)
        self.make(self.paths[2], offsets)
        self.check('unresolved_divergence', 1)
        self.make(self.paths[3], offsets)
        self.check('repeatable_change', 1)
        self.make(self.paths[3], [5*audit.CHUNK+55])
        self.check('unresolved_divergence', 1)

    def test_distinct_valid_journal(self):
        self.make(self.paths[3], [3*audit.PAGE+44])
        row = self.check('unresolved_divergence', 1)['confirm']
        self.assertFalse(row['journal_equal'])
        self.assertTrue(row['headers_equal'])

    def test_forged_reports(self):
        f = self.paths[1]/'snapshot.json'
        old = f.read_bytes()
        for key, value in [('writes', [1]), ('manifest', 'x'), ('seed', 'x'), ('gpt', 'x'),
                           ('sha256', 'x'), ('chunks', ['0'*64]*6), ('headers', []), ('journal', {})]:
            with self.subTest(key=key):
                report = json.loads(old)
                report[key] = value
                f.write_text(json.dumps(report))
                self.check('invalid_input', 2)
        f.write_bytes(old.replace(b'"pending": true', b'"pending": 1'))
        self.check('invalid_input', 2)
        f.write_bytes(b'{"writes": [],' + old[1:])
        self.check('invalid_input', 2)

    def test_boundaries(self):
        for name in self.pages:
            with self.subTest(name=name):
                p = self.paths[3]/f'after-{name}'/'data.bin'
                data = bytearray(p.read_bytes())
                data[0] ^= 1
                p.write_bytes(data)
                self.check('invalid_input', 2)
                p.write_bytes(self.pages[name])

    def test_gzip_crc_length_trailer_and_wrong_bytes(self):
        f = self.paths[2]/'clone.raw.gz'
        data = f.read_bytes()
        for n, bad in enumerate([data[:-2], data+b'\0', data+gzip.compress(b''),
                                 data[:-8]+bytes(8), gzip.compress(self.data[:-1]),
                                 gzip.compress(self.data+b'x'), gzip.compress(bytes(len(self.data)))]):
            with self.subTest(case=n):
                f.write_bytes(bad)
                self.check('invalid_input', 2)

    def test_wrong_headers_and_journal(self):
        f = self.paths[1]/'chunk-0/data.bin'
        old = f.read_bytes()
        for at in (1024, 1024+104, 2*audit.PAGE, 3*audit.PAGE):
            bad = bytearray(old)
            bad[at] ^= 1
            f.write_bytes(bad)
            self.assertEqual(self.check('invalid_input', 2)['first']['check'], 'volume')

    def test_missing_extra_or_changed_part(self):
        f = self.paths[1]/'chunk-2/data.bin'
        old = f.read_bytes()
        for bad in (old[:-1], old+b'x', b'x'+old[1:]):
            f.write_bytes(bad)
            self.check('invalid_input', 2)
        f.write_bytes(old)
        (self.paths[2]/'chunk-6').mkdir()
        self.check('invalid_input', 2)
        (self.paths[2]/'chunk-6').rmdir()
        f.unlink()
        self.check('invalid_input', 2)

    def test_reused_input(self):
        original = self.paths[2]
        self.paths[2] = self.paths[1]
        self.check('invalid_input', 2)
        self.paths[2] = original
        (original/'clone.raw.gz').unlink()
        os.link(self.paths[1]/'clone.raw.gz', original/'clone.raw.gz')
        self.check('invalid_input', 2)

    def test_late_mutation(self):
        original = audit.differences

        def compare_and_change(base, other):
            result = original(base, other)
            if other.root == self.paths[-1]:
                (self.paths[1]/'chunk-5/data.bin').write_bytes(b'')
            return result

        with patch.object(audit, 'differences', compare_and_change):
            self.assertEqual(self.check('invalid_input', 2)['first']['check'], 'final_recheck')


if __name__ == '__main__':
    unittest.main()
