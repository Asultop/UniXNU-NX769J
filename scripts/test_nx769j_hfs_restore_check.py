"""Exercise the offline restore against two small synthetic six-chunk snapshots."""
import gzip
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import nx769j_hfs_restore_check as check
from nx769j_hfs_snapshot import win


class Restore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dirs = (self.root / 'a', self.root / 'b')
        page = check.PAGE
        size = 24 * page
        raw = bytearray(size)
        for pos, flags in ((1024, 0x80002000), (size-1024, 0x80002100)):
            struct.pack_into('>IIII', raw, pos, 0x48580005, flags, 0, 2)
            struct.pack_into('>III', raw, pos+40, page, 24, 10)
            raw[pos+104:pos+112] = bytes.fromhex(check.VOLUME)
        struct.pack_into('>I32xQQ', raw, page*2, 1, page*3, page*4)
        struct.pack_into('<IIQQQIIII', raw, page*3, 0x4a4e4c78, 0x12345678,
                         page*2, page, page*4, 0, 0, page, 1525865)
        raw[-1] = 91
        self.raw = bytes(raw)
        for changes in (patch.multiple(check, SIZE=size, CHUNK=page*4, STEP=page*2,
                                       IMAGE=hashlib.sha256(raw).hexdigest()),
                        patch.multiple(win, BYTES=size, BLOCKS=24)):
            changes.start()
            self.addCleanup(changes.stop)
        chunks = [hashlib.sha256(raw[i:i+check.CHUNK]).hexdigest()
                  for i in range(0, size, check.CHUNK)]
        self.report = dict(chunks=chunks, writes=[], sha256=check.IMAGE, gpt=check.GPT,
                           manifest=check.ROOT, seed=check.SEED,
                           **check.inspect_volume(lambda off, n: raw[off:off+n], check.VOLUME))
        for directory in self.dirs:
            directory.mkdir()
            (directory/'clone.raw.gz').write_bytes(gzip.compress(raw))
        self.save()

    def save(self):
        for directory in self.dirs:
            (directory/'snapshot.json').write_text(json.dumps(self.report))

    def test_installed_geometry(self):
        self.assertEqual(check.BASE, 16 << 30)
        self.assertEqual(check.BASE // check.PAGE + win.disk.UNIXNU[0], win.FIRST)
        self.assertEqual(win.FIRST + 3 * (1 << 30) // check.PAGE, win.disk.FIRST - 262144)

    def test_readback_and_cleanup(self):
        with patch.object(tempfile, 'tempdir', str(self.root)):
            result = check.rehearse(*self.dirs)
        self.assertEqual(set(self.root.iterdir()), set(self.dirs))
        self.assertEqual(result['sha256'], check.IMAGE)
        self.assertEqual(result['bytes_read_back'], len(self.raw))
        self.assertTrue(result['pending'] and result['primary_last'] and result['offline'])
        self.assertEqual(result['rejected_ranges'], 6)

    def test_independent_inputs(self):
        with self.assertRaisesRegex(ValueError, 'same backup'):
            check.rehearse(self.dirs[0], self.dirs[0])
        (self.dirs[1]/'snapshot.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'different snapshot'):
            check.rehearse(*self.dirs)

    def test_forged_metadata(self):
        for key in ('gpt', 'seed', 'manifest', 'writes', 'sha256'):
            with self.subTest(key=key), patch.dict(self.report, {key: 'invalid'}):
                self.save()
                with self.assertRaisesRegex(ValueError, 'identity'):
                    check.rehearse(*self.dirs)
        self.report['journal']['pending'] = False
        self.save()
        with self.assertRaisesRegex(ValueError, 'journal mismatch'):
            check.rehearse(*self.dirs)

    def test_corrupt_truncated_or_oversized(self):
        for raw, error in ((self.raw[:-1], 'short image'), (self.raw + b'X', 'trailing'),
                           (self.raw[:-1] + b'X', 'backup data mismatch')):
            with self.subTest(error=error):
                (self.dirs[1]/'clone.raw.gz').write_bytes(gzip.compress(raw))
                with self.assertRaisesRegex(ValueError, error):
                    check.rehearse(*self.dirs)

    def test_equal_corruption_never_publishes_primary(self):
        window = check.SimulatedWindow(self.root)
        with window.file:
            bad = self.raw[:-1] + b'X'
            with self.assertRaisesRegex(ValueError, 'chunk digest'):
                check.verify_streams([io.BytesIO(bad).read, io.BytesIO(bad).read], self.report, window)
            self.assertEqual(window.read(0, check.PAGE), bytes(check.PAGE))
            window.guards()

    def test_failure_at_last_write(self):
        window = check.SimulatedWindow(self.root)
        with window.file:
            store = window.write

            def interrupt(at, data):
                if at == check.BASE:
                    raise OSError('interrupted')
                store(at, data)

            with patch.object(window, 'write', interrupt), self.assertRaisesRegex(OSError, 'interrupted'):
                check.verify_streams([io.BytesIO(self.raw).read], self.report, window)
            self.assertEqual(window.read(0, check.PAGE), bytes(check.PAGE))
            self.assertEqual(window.read(check.PAGE, check.SIZE-check.PAGE), self.raw[check.PAGE:])
            window.guards()

    def test_boundary_and_guard_corruption(self):
        for pos, error in ((0, 'left'), (check.PAGE + check.SIZE, 'right')):
            window = check.SimulatedWindow(self.root)
            with self.subTest(pos=pos), window.file:
                window.boundaries()
                window.file.seek(pos)
                byte = window.file.read(1)[0]
                window.file.seek(pos)
                window.file.write(bytes([byte ^ 1]))
                with self.assertRaisesRegex(ValueError, error):
                    window.guards()

    def test_corrupted_readback(self):
        store = check.SimulatedWindow.write

        def damage(window, at, data):
            store(window, at, data)
            if at == check.BASE:
                store(window, check.BASE + check.SIZE - check.PAGE, bytes(check.PAGE))

        with patch.object(check.SimulatedWindow, 'write', damage), self.assertRaisesRegex(ValueError, 'chunk'):
            check.rehearse(*self.dirs)


if __name__ == '__main__':
    unittest.main()
