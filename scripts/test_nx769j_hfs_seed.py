#!/usr/bin/env python3
"""Portable HFS seed checks. Set NX769J_R255_RAMDISK for the pinned input test."""
import hashlib
import importlib.util
import os
from pathlib import Path
import plistlib
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('hfs_seed', HERE / 'build-nx769j-hfs-seed.py')
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)


def journal(image):
    with image.open('rb') as stream:
        stream.seek(1024)
        header = stream.read(512)
        seed.check_header(header)
        clean = bool(struct.unpack_from('>I', header, 4)[0] & 0x100)
        stream.seek(struct.unpack_from('>I', header, 12)[0] * 4096 + 36)
        position, size = struct.unpack('>QQ', stream.read(16))
        stream.seek(position)
        magic, endian, start, end, length = struct.unpack('<IIQQQ', stream.read(32))
        seed.require((magic, endian, length) == (0x4A4E4C78, 0x12345678, size) and
                     0 < start <= size and 0 < end <= size, 'Invalid internal journal')
        return clean, start, end


@unittest.skipUnless(sys.platform == 'darwin' and os.getenv('NX769J_HFS_SEED_RAW'),
                     'macOS only, specify NX769J_HFS_SEED_RAW and NX769J_HFS_SEED_SHA256')
class RemountTests(unittest.TestCase):
    def test_disposable_copy(self):
        # sudo -n env NX769J_HFS_SEED_RAW=seed.raw NX769J_HFS_SEED_SHA256=... \
        #   python3 -B scripts/test_nx769j_hfs_seed.py RemountTests
        original = Path(os.environ['NX769J_HFS_SEED_RAW']).absolute()
        self.assertTrue(stat.S_ISREG(original.lstat().st_mode))
        self.assertEqual(original.stat().st_size, seed.SIZE)
        work = Path(tempfile.mkdtemp(prefix='.hfs-check-', dir=original.parent)).resolve()
        image, crash, mount = work / 'work.raw', work / 'live.raw', work / 'mount'
        mount.mkdir()
        subprocess.run(['/bin/cp', '-c', original, image], check=True)
        self.assertFalse(original.samefile(image))
        with image.open('rb') as stream:
            self.assertEqual(hashlib.file_digest(stream, 'sha256').hexdigest(),
                             os.environ['NX769J_HFS_SEED_SHA256'])
        path = mount / 'mobile/Library/Preferences/org.unixnu.hfs-test.plist'
        db = mount / 'test.sqlite'

        def write(number):
            pending = path.with_suffix('.new')
            with pending.open('xb') as stream:
                plistlib.dump({'generation': number}, stream)
                os.fchown(stream.fileno(), 501, 501)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(pending, path)

        def verify(number):
            self.assertEqual((mount / seed.MARKER).read_bytes(), seed.STAMP)
            self.assertEqual(path.stat().st_uid, 501)
            self.assertEqual(plistlib.loads(path.read_bytes()), {'generation': number})
            self.assertEqual(seed.attributes(mount / 'alias'), attrs)
            self.assertTrue((mount / 'alias').samefile(mount / 'case'))
            self.assertEqual((mount / 'Case').read_bytes(), b'distinct')
            self.assertEqual(os.readlink(mount / 'link'), 'case')
            conn = sqlite3.connect(f'file:{db}?mode=rw', uri=True)
            try:
                self.assertEqual(conn.execute('pragma integrity_check').fetchall(), [('ok',)])
                self.assertEqual(conn.execute('select count(*),max(id) from items').fetchone(), (2048, 2047))
                self.assertEqual(conn.execute('pragma wal_checkpoint(truncate)').fetchone(), (0, 0, 0))
            finally:
                conn.close()

        with seed.attach(image, mount, 'hfs', False):
            self.assertEqual((mount / seed.MARKER).read_bytes(), seed.STAMP)
            write(1)
            probe = mount / 'case'
            probe.write_bytes(b'original')
            (mount / 'Case').write_bytes(b'distinct')
            os.link(probe, mount / 'alias')
            os.symlink('case', mount / 'link')
            subprocess.run(['/bin/chmod', '+a', 'everyone allow read', probe], check=True)
            subprocess.run(['/usr/bin/xattr', '-w', 'org.unixnu.probe', 'fixture', probe], check=True)
            attrs = seed.attributes(probe)
            self.assertTrue(all(attrs))
            subprocess.run([sys.executable, '-B', '-c', """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
assert db.execute('pragma journal_mode=wal').fetchone()[0] == 'wal'
db.execute('pragma synchronous=full')
db.execute('pragma fullfsync=on')
db.execute('pragma wal_autocheckpoint=0')
db.execute('create table items(id integer primary key, data blob)')
db.executemany('insert into items values (?,zeroblob(4096))', ((i,) for i in range(2048)))
db.commit()
db.execute('insert into items values (4096,zeroblob(4096))')
os._exit(0)
""", db], check=True)
            wal = Path(str(db) + '-wal').stat().st_size
            self.assertGreater(wal, 0)
            # APFS clone of the new mounted file, before the HFS clean detach.
            # Never interrupt a device or edit the journal to fake a recovery.
            subprocess.run(['/bin/cp', '-c', image, crash], check=True)
            dirty = journal(crash)
            print('WAL bytes', wal, 'live snapshot (clean, start, end)', dirty, flush=True)
        self.assertFalse(dirty[0])
        for copy in (image, crash):
            with seed.attach(copy, mount, 'hfs', False):
                verify(1)
                write(2)
            with seed.attach(copy, mount, 'hfs', False):
                verify(2)
            clean, start, end = journal(copy)
            print(copy.name, 'after two remounts', (clean, start, end), flush=True)
            self.assertTrue(clean)
            self.assertEqual(start, end)
        image.unlink()
        crash.unlink()
        mount.rmdir()
        work.rmdir()


class SeedTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def test_owned_paths_are_never_reused(self):
        existing = self.root / 'existing.raw'
        existing.write_bytes(b'keep')
        with patch.object(seed.subprocess, 'check_call') as execute:
            for target in (existing, self.root / 'disk.img', self.root / 'disk0'):
                with self.assertRaisesRegex(ValueError, 'new .raw'):
                    seed.build(existing, target)
            execute.assert_not_called()
        self.assertEqual(existing.read_bytes(), b'keep')

    def test_refuse_wrong_size_or_digest_before_mount(self):
        wrong = self.root / 'other'
        with patch.object(seed.subprocess, 'check_output') as mount:
            wrong.write_bytes(b'other')
            with self.assertRaisesRegex(ValueError, 'R255 packed'):
                seed.unpack(wrong)
            with wrong.open('r+b') as stream:
                stream.truncate(23611968)
            with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                seed.unpack(wrong)
            mount.assert_not_called()

    def test_symlink_and_parent_traversal_rejected(self):
        for bad in ('../escape', '/root', './child'):
            with self.assertRaisesRegex(ValueError, 'Unsafe directory'):
                seed.directory(self.root, bad, 0)
        destination = self.root / 'other'
        destination.mkdir()
        try:
            (self.root / 'mobile').symlink_to(destination, target_is_directory=True)
        except OSError as error:
            self.skipTest(f'Host disallows test links ({error})')
        with self.assertRaisesRegex(ValueError, 'Invalid seed directory'):
            seed.directory(self.root, 'mobile/Library', 501)
        link = self.root / 'new.raw'
        link.symlink_to(destination / 'missing')
        with self.assertRaisesRegex(ValueError, 'new .raw'):
            seed.build(destination, link)
        self.assertFalse(list(destination.iterdir()))

    def test_owner_disk_is_not_the_seed(self):
        mounts = {'system-entities': [{'dev-entry': '/dev/disk6', 'mount-point': str(self.root)}]}
        info = dict(MountPoint=str(self.root), GlobalPermissionsEnabled=True, Writable=False,
                    FilesystemType='apfs', VolumeUUID='8B08A137-2902-40D5-8DC1-44B8F570ABB8')
        with patch.object(seed.subprocess, 'check_output', side_effect=list(map(plistlib.dumps, [mounts, info]))) as run, \
                patch.object(seed.subprocess, 'run') as detach:
            with self.assertRaisesRegex(ValueError, 'seed UUID'):
                with seed.attach(self.root / 'seed.raw', self.root, 'apfs', True):
                    self.fail('Unexpected owner volume')
            self.assertIn('-readonly', run.call_args_list[0].args[0])
            detach.assert_called_once_with([seed.HDI, 'detach', '-quiet', '/dev/disk6'], check=True)

    def test_journal_and_geometry(self):
        header = bytearray(512)
        struct.pack_into('>2sHIII', header, 0, b'HX', 5, 0x2100, 0, 2)
        struct.pack_into('>II', header, 40, 4096, 786432)
        seed.check_header(header)
        for offset, value in ((0, 0), (3, 4), (6, 1), (15, 0), (42, 3), (47, 9)):
            bad = header.copy()
            bad[offset] = value
            with self.assertRaisesRegex(ValueError, 'HFSX'):
                seed.check_header(bad)

    def test_board_skeleton_and_legacy_stores(self):
        names, prefs = seed.policy()
        self.assertEqual(len(prefs), 4)
        self.assertEqual(len(names), 26)
        tree = seed.skeleton(names)
        self.assertEqual(tree['db/diagnostics/timesync'], 272)
        self.assertEqual(tree['mobile/Containers/Data/Application'], 501)
        self.assertEqual(tree['containers/Shared/SystemGroup'], 0)
        activation = 'containers/Shared/SystemGroup/systemgroup.com.apple.mobileactivationd'
        self.assertEqual(tree[activation + '/Library'], 501)
        self.assertEqual(tree[activation + '/Library/ucrt'], 0)
        self.assertTrue(seed.transient('db/diagnostics/old.trace'))
        self.assertTrue(seed.transient('mobile/Library/Caches/FrontBoard/store'))
        self.assertFalse(seed.transient('db/uuidtext-copy/private'))
        self.assertFalse(seed.transient('mobile/Library/Preferences/com.apple.springboard.plist'))

    def test_seed_materialization_and_duplicate_refusal(self):
        names, prefs = seed.policy()
        wallpapers = {'a/main.caml': b'example', 'b/main.caml': b'example'}
        with patch.object(os, 'chown', create=True), patch.object(os, 'fchown', create=True), \
                patch.object(os, 'fchmod', create=True):
            seed.populate(self.root, names, prefs, wallpapers)
            a = self.root / 'nx769j-wallpaper/a/main.caml'
            self.assertTrue(a.samefile(self.root / 'nx769j-wallpaper/b/main.caml'))
            self.assertEqual(a.read_bytes(), b'example')
            self.assertEqual((self.root / seed.MARKER).read_bytes(), seed.STAMP)
            self.assertTrue((self.root / 'db/uuidtext/.migrated').is_file())
            pref = self.root / 'mobile/Library/Preferences/com.apple.springboard.plist'
            self.assertEqual(pref.read_bytes(), prefs[pref.name])
            pref.write_bytes(b'changed by user')
            with self.assertRaisesRegex(ValueError, 'preexisting preference'):
                seed.populate(self.root, names, prefs, wallpapers)
            self.assertEqual(pref.read_bytes(), b'changed by user')

    def test_readback_detects_metadata_loss(self):
        record = (stat.S_IFREG | 0o644, 501, 501, 'a', b'hash', [b'allow read'], b'attribute')
        for index in range(len(record)):
            changed = list(record)
            changed[index] = None
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                seed.compare({'a': record}, {'a': changed})
        with self.assertRaisesRegex(ValueError, 'Missing'):
            seed.compare({'a': record}, {})

    @unittest.skipUnless(os.getenv('NX769J_R255_RAMDISK'), 'No R255 ramdisk specified')
    def test_actual_r255_seed_and_wallpaper(self):
        extents, files = seed.unpack(Path(os.environ['NX769J_R255_RAMDISK']))
        self.assertEqual(len(extents), 5)
        self.assertEqual(sum(len(data) for _, data in extents), 1155184 - 112)
        self.assertEqual(len(files), 100)
        self.assertEqual(len(set(files.values())), 34)
        self.assertTrue(any(name.endswith('/main.caml') for name in files))
        uuids = [uuid.UUID(bytes=data[i + 240:i + 256]) for _, data in extents
                 for i in range(0, len(data), 4096) if data[i + 32:i + 36] == b'APSB']
        self.assertEqual(uuids, [uuid.UUID(seed.SEED_UUID)] * 4)
        self.assertEqual(len({hashlib.sha256(data).digest() for data in files.values()}), 34)


if __name__ == '__main__':
    unittest.main()
