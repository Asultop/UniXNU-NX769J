#!/usr/bin/env python3
"""Portable tests. NX769J_R256_RAW optionally selects a 3 GiB read-only fixture."""
import hashlib
import ctypes
import errno
import importlib.util
import os
from pathlib import Path
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch


def bv41(data):
    """One synthetic LZ4 literal run with an Apple frame header and terminator."""
    n = len(data)
    run = bytes([min(n, 15) << 4])
    if n >= 15:
        extra, last = divmod(n - 15, 255)
        run += b'\xff' * extra + bytes([last])
    payload = run + data
    return struct.pack('<4sII', b'bv41', n, len(payload)) + payload + b'bv4$'


def repeated_byte_frame(byte=b'A'):
    """One literal, an overlapping match, then the final five literals."""
    extra, last = divmod(65536 - 1 - 5 - 19, 255)
    payload = b'\x1f' + byte + b'\x01\x00' + b'\xff' * extra + bytes([last]) + b'\x50' + byte * 5
    return struct.pack('<4sII', b'bv41', 65536, len(payload)) + payload + b'bv4$'


spec = importlib.util.spec_from_file_location('resize', Path(__file__).with_name('resize-nx769j-hfs-clone.py'))
resize = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resize)


def header(size):
    raw = bytearray(512)
    struct.pack_into('>2sHI4sII', raw, 0, b'HX', 5, 0x2100, b'HFSJ', 2, resize.CREATED)
    struct.pack_into('>II', raw, 40, 4096, size // 4096)
    raw[104:112] = resize.FINDER_ID
    struct.pack_into('>Q', raw, 112, size // 4096 // 8)
    return raw


class ResizeTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.source = self.root / 'image.raw'
        self.size = 4 << 20
        self.output = self.root / 'new'
        with self.source.open('xb') as stream:
            stream.truncate(self.size)
            for offset in (1024, self.size - 1024):
                stream.seek(offset)
                stream.write(header(self.size))
            stream.seek(8192)
            stream.write(struct.pack('>I32xQQ', 1, 12288, 16384))
            stream.seek(12288)
            stream.write(struct.pack('<IIQQQ', 0x4a4e4c78, 0x12345678, 512, 512, 16384))
        self.sha = hashlib.sha256(self.source.read_bytes()).hexdigest()

    def test_size_and_no_overwrite(self):
        with self.assertRaisesRegex(ValueError, 'image type'):
            resize.validate(self.source, self.sha, self.output, 16)
        with patch.object(resize, 'BASE', self.size):
            for size in (3, 15, 33):
                with self.assertRaisesRegex(ValueError, 'capacity'):
                    resize.validate(self.source, self.sha, self.output, size)
            for size in (16, 24, 32):
                resize.validate(self.source, self.sha, self.output, size)
            for out in (self.root, self.source):
                with self.assertRaisesRegex(ValueError, 'new directory'):
                    resize.validate(self.source, self.sha, out, 16)
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                resize.validate(self.source, 'not a digest', self.output, 16)
        self.assertEqual(resize.file_digest(self.source), self.sha)

    def test_wrong_hash_stops_before_clone_or_attach(self):
        with patch.object(resize, 'BASE', self.size), patch.object(resize.sys, 'platform', 'darwin'), \
                patch.object(os, 'geteuid', return_value=0, create=True), \
                patch.object(resize, 'copy_new') as clone, patch.object(resize, 'attached') as attach:
            with self.assertRaisesRegex(ValueError, 'Source SHA-256 mismatch'):
                resize.grow(self.source, '0' * 64, self.output, 16)
            clone.assert_not_called()
            attach.assert_not_called()
        self.assertEqual(resize.file_digest(self.source), self.sha)

    def test_alias_and_link_rejected(self):
        alias = self.root / 'alias'
        os.link(self.source, alias)
        with self.assertRaisesRegex(ValueError, 'link count'):
            resize.inspect(alias, self.size, False)
        with self.assertRaisesRegex(ValueError, 'exists'):
            resize.copy_new(self.source, alias, self.size)
        try:
            self.output.symlink_to(self.source)
        except OSError:
            self.skipTest('Host lacks symlink privileges')
        with self.assertRaisesRegex(ValueError, 'image type'):
            resize.identity(self.output, self.size)

    def test_volume_identity_and_geometry(self):
        for gib in (3, 16, 32):
            size = gib << 30
            expected = header(size)
            self.assertEqual(resize.check_header(expected, size), (0x2100, 2))
            for index in (0, 3, 6, 15, 16, 42, 47, 104, 111):
                changed = expected.copy()
                changed[index] ^= 0x20 if index == 6 else (2 if index == 15 else 1)
                with self.assertRaises(ValueError):
                    resize.check_header(changed, size)

    def test_secondary_header_and_bitmap_required(self):
        self.assertTrue(resize.inspect(self.source, self.size, True)['clean'])
        with self.source.open('r+b') as stream:
            stream.seek(1024 + 112)
            stream.write(bytes(8))
        with self.assertRaisesRegex(ValueError, 'bitmap'):
            resize.inspect(self.source, self.size, True)
        with self.source.open('r+b') as stream:
            stream.seek(self.size - 1024)
            stream.write(b'H+')
        with self.assertRaisesRegex(ValueError, 'identity'):
            resize.inspect(self.source, self.size, True)

    def test_journal_must_be_replayed(self):
        with self.source.open('r+b') as stream:
            stream.seek(12288 + 16)
            stream.write(struct.pack('<Q', 9000))
        self.assertFalse(resize.inspect(self.source, self.size, False)['clean'])
        with self.assertRaisesRegex(ValueError, 'not clean'):
            resize.inspect(self.source, self.size, True)
        with self.source.open('r+b') as stream:
            stream.seek(8192 + 36)
            stream.write(struct.pack('>Q', self.size))
        with self.assertRaisesRegex(ValueError, 'location'):
            resize.inspect(self.source, self.size, False)

    def test_high_probe_checks_physical_range(self):
        boundary = 1 << 20
        page = os.urandom(4096)
        with patch.object(resize, 'BASE', boundary):
            with self.source.open('r+b') as stream:
                stream.seek(boundary - 4096)
                stream.write(page)
            with self.assertRaisesRegex(ValueError, 'not found'):
                resize.find_high_page(self.source, page, self.size)
            with self.source.open('r+b') as stream:
                stream.seek(boundary + 4096)
                stream.write(page)
            self.assertEqual(resize.find_high_page(self.source, page, self.size), boundary + 4096)

    def test_metadata_and_wal_change_are_fatal(self):
        record = tuple(range(13))
        name = 'private/name.db-wal'
        entries = {name: record}
        self.assertEqual(resize.compare(entries, entries)['wal_files'], 1)
        for index in range(len(record)):
            changed = list(record)
            changed[index] = None
            with self.assertRaises(ValueError) as caught:
                resize.compare(entries, {name: changed})
            self.assertNotIn(name, str(caught.exception))
        with self.assertRaisesRegex(ValueError, 'inventory'):
            resize.compare(entries, {})

    def test_distinct_high_windows(self):
        for gib in (16, 24, 32):
            size = gib << 30
            windows = resize.probe_windows(size)
            self.assertEqual([lo for lo, hi in windows],
                             [3 << 30, 4 << 30, 8 << 30, size - (64 << 20)])
            for i, (lo, hi) in enumerate(windows):
                self.assertTrue(lo < hi <= size)
                self.assertEqual((lo | hi) % resize.BLOCK, 0)
                if i:
                    self.assertGreaterEqual(lo, windows[i - 1][1])
        with self.assertRaises(ValueError):
            resize.probe_windows(8 << 30)

    def test_preserve_exact_compressed_representation(self):
        inline = struct.pack('<IIQ', 0x636d7066, 15, 64) + bv41(b'A' * 64)
        external = struct.pack('<IIQ', 0x636d7066, 16, 65537)
        first, last = repeated_byte_frame(), bv41(b'B')
        fork = struct.pack('<III', 12, 12+len(first), 12+len(first)+len(last)) + first + last
        digest = lambda b: hashlib.sha256(b).hexdigest()
        self.assertEqual(resize.compressed_record(inline, None, 64),
                         ('raw-decmpfs', 15, 64, digest(inline), None, digest(b'A'*64)))
        actual = resize.compressed_record(external, fork, 65537)
        self.assertEqual(actual, ('raw-decmpfs', 16, 65537, digest(external), digest(fork),
                                  digest(b'A'*65536 + b'B')))
        row = (*range(10), actual, 'acl', 'xattrs')
        proof = resize.compare({'file': row}, {'file': row})
        self.assertEqual(proof['stored_compressed_files'], 1)
        self.assertTrue(proof['all_regular_files_decoded'])
        self.assertEqual(proof['decoded_compressed_files'], 1)
        unresolved = (*range(10), actual[:5], 'acl', 'xattrs')
        self.assertFalse(resize.compare({'file': unresolved}, {'file': unresolved})['all_regular_files_decoded'])
        for idx in (3, 4, 5):
            changed = list(actual)
            changed[idx] = '0'*64
            with self.assertRaisesRegex(ValueError, 'Changed content'):
                resize.compare({'file': row}, {'file': (*range(10), tuple(changed), 'acl', 'xattrs')})
        for attr, data, length in [(inline[:15], None, 64), (inline[:16], None, 64),
                                   (inline, None, 65), (inline, fork, 64),
                                   (external, None, 65537), (external, fork[:-1], 65537),
                                   (external, fork[:-1]+b'x', 65537), (inline+b'x', None, 64),
                                   (external, struct.pack('<III',12,12,19)+b'x'*7, 65537),
                                   (external, struct.pack('<III',16,17,19)+b'x'*7, 65537),
                                   (external, fork, 4 << 30)]:
            with self.assertRaises(ValueError):
                resize.compressed_record(attr, data, length)

    def test_invalid_frames_fail_closed(self):
        header = struct.pack('<IIQ', 0x636d7066, 15, 64)
        original = bv41(b'x' * 64)
        for data in (b'', b'bv41'+bytes(12), b'bv4-'+original[4:], original[:-1],
                     original+original, original[:-4]+b'junk', original[:-4]+b'x'+original[-4:],
                     original[:8]+struct.pack('<I', 0)+original[12:],
                     original[:4]+struct.pack('<I', 63)+original[8:],
                     struct.pack('<4sII', b'bv41', 64, 3)+b'\x00\x00\x00bv4$'):
            with self.assertRaises(ValueError):
                resize.compressed_record(header+data, None, 64)
        # The advertised size matches the outer header but not the actual LZ4 expansion.
        for n in (63, 65):
            malformed = original[:4] + struct.pack('<I', n) + original[8:]
            with self.assertRaises(ValueError):
                resize.compressed_record(struct.pack('<IIQ', 0x636d7066, 15, n)+malformed, None, n)

    def test_content_read_fallback_is_explicit_and_fail_closed(self):
        class Info:
            st_flags = 32
            st_size = 64
        with patch.object(resize, 'file_digest', side_effect=OSError(errno.EIO, 'open')), \
                patch.object(resize, 'compressed_content', return_value=('raw-decmpfs', 15, 64, 'hash', None)) as raw:
            with self.assertRaises(OSError):
                resize.content(self.source, Info(), False)
            self.assertFalse(raw.called)
            self.assertEqual(resize.content(self.source, Info(), True)[0], 'raw-decmpfs')
            Info.st_flags = 0
            with self.assertRaises(OSError):
                resize.content(self.source, Info(), True)
            self.assertEqual(raw.call_count, 1)
        Info.st_flags = 32
        with patch.object(resize, 'file_digest', side_effect=OSError(errno.EACCES, 'open')):
            with self.assertRaises(OSError):
                resize.content(self.source, Info(), True)

    def test_probe_cannot_borrow_a_different_window(self):
        page = os.urandom(4096)
        with patch.object(resize, 'BASE', 1 << 20):
            with self.source.open('r+b') as out:
                out.seek((2 << 20) + 4096)
                out.write(page)
            self.assertEqual(resize.find_high_page(self.source, page, self.size, 2 << 20, 3 << 20),
                             (2 << 20) + 4096)
            for start, end in [(1 << 20, 2 << 20), (3 << 20, 4 << 20)]:
                with self.assertRaisesRegex(ValueError, 'not found'):
                    resize.find_high_page(self.source, page, self.size, start, end)

    def test_unsupported_clone_never_falls_back(self):
        with patch.object(resize, '_clonefile', side_effect=OSError('clone refused')), \
                patch.object(resize.subprocess, 'run') as cp:
            with self.assertRaisesRegex(OSError, 'clone refused'):
                resize.copy_new(self.source, self.output, self.size)
            cp.assert_not_called()
            self.assertFalse(self.output.exists())

    def test_control_refuses_ordinary_directory(self):
        with patch.object(resize.ctypes, 'CDLL') as libc:
            with self.assertRaisesRegex(ValueError, 'private mount'):
                resize.hfs_control(self.root, resize.RESIZE_VOLUME, 16 << 30)
            libc.assert_not_called()

    def test_special_errors_are_specific_and_compared(self):
        with patch.object(resize, 'read_acl', return_value='none'), \
                patch.object(resize, 'read_xattrs', side_effect=OSError(errno.ENOTSUP, 'unsupported')):
            pair = tuple(resize.attributes(self.source, stat.S_IFSOCK))
            self.assertEqual(pair, ('none', 'unsupported:' + errno.errorcode[errno.ENOTSUP]))
            for kind in (stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK):
                with self.assertRaises(OSError):
                    tuple(resize.attributes(self.source, kind))
            meta = {'run/service.sock': (*range(11), *pair)}
            self.assertEqual(sum(resize.compare(meta, meta)['special_node_errors'].values()), 1)
            with self.assertRaisesRegex(ValueError, 'xattrs'):
                resize.compare(meta, {'run/service.sock': (*range(11), 'none', 'none')})

    def test_attribute_reads_do_not_follow_links(self):
        with patch.object(resize, 'metadata_api') as api:
            lib = api.return_value
            lib.acl_get_link_np.return_value = 11
            lib.acl_size.return_value = 4
            lib.acl_copy_ext.side_effect = lambda buf, *_: ctypes.memmove(buf, b'aclx', 4) and 4

            def put(buffer, data):
                if buffer is not None:
                    ctypes.memmove(buffer, data, len(data))
                return len(data)

            lib.listxattr.side_effect = lambda path, buf, size, flags: put(buf, b'name\0')
            lib.getxattr.side_effect = lambda path, name, buf, *args: put(buf, b'value')
            acl, attrs = tuple(resize.attributes(self.source, stat.S_IFLNK))
            self.assertEqual(acl, hashlib.sha256(b'aclx').hexdigest())
            self.assertEqual(attrs, hashlib.sha256(b'name\0' + struct.pack('>Q', 5) + b'value').hexdigest())
            lib.acl_free.assert_called_once_with(11)
            for api in (lib.listxattr, lib.getxattr):
                self.assertEqual([call.args[-1] for call in api.call_args_list], [1, 1])

    @unittest.skipUnless(os.getenv('NX769J_R256_RAW'), 'No read-only R256 fixture')
    def test_original_headers(self):
        image = Path(os.environ['NX769J_R256_RAW'])
        info = resize.inspect(image, 3 << 30, False)
        self.assertEqual(info['bytes'], 3 << 30)
        self.assertEqual(info['journal_bytes'], 8 << 20)


if __name__ == '__main__':
    unittest.main()
