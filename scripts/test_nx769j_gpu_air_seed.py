"""Offline NX769J AIR parser tests. Synthetic bytes never enter a driver."""
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import nx769j_gpu_air_seed as air
    from . import nx769j_gpu_air_header as header
else:
    import nx769j_gpu_air_seed as air
    import nx769j_gpu_air_header as header


def checksum(blob):
    blob[96:128] = sha256(blob[:96] + blob[128:]).digest()
    return blob


def sample(number=1, *, counts=(1, 1, 1, 1, 1, 1, 1), stage=1):
    # An inert test payload. Use explicit encoder offsets independently of the reader.
    key = sha256(str(number).encode()).digest()
    rev = air.REVISION
    code = bytes(128)
    n = 757 + len(code) + sum(a * b for a, b in zip(counts, (104, 108, 108, 80, 24, 136, 4)))
    blob = bytearray(n)
    struct.pack_into('<4s15I', blob, 0, b'NMAC', 12, 6, 0x43051401, n - 128, 157,
                     len(code), *counts, 0, 0)
    blob[64:96] = key
    blob[128:285] = rev
    struct.pack_into('<6I', blob, 285, 0x43051401, stage, 24, len(code), 1, 1)
    blob[361:393] = sha256(code).digest()
    blob[757:885] = code
    blob[-1] = number % 256
    return checksum(blob)


def records(blob, i=1):
    rows = [f'NX769J AIRB i={i} k={blob[64:96].hex()} n={len(blob)}\r\n'.encode()]
    for offset in range(0, len(blob), 96):
        rows.append(f'NX769J AIRD i={i} o={offset} v={blob[offset:offset+96].hex()}\r\n'.encode())
    return [*rows, f'NX769J AIRE i={i}\r\n'.encode()]


def parse(rows, previous=()):
    return air.parse_stream(io.BytesIO(b''.join(rows)), set(previous))


class Format(unittest.TestCase):
    def test_exact_revision_and_stages(self):
        self.assertEqual(sha256(air.REVISION).hexdigest(),
                         '7207ad222ffa0aaeb1b12314fb4e932007d702820b6a8963484d8fa17508831a')
        for stage in range(3):
            blob = sample(stage=stage)
            self.assertEqual(air.validate_blob(blob, blob[64:96].hex()), stage)

    def test_resealed_field_corruption(self):
        # Recompute the outer digest so nested format failures stay observable.
        offsets = [(0, 0), (4, 11), (8, 5), (12, 0), (16, 129), (20, 156), (24, 0),
                   (24, 0xffffffff), (56, 1), (60, 1), (128, 0), (285, 0), (289, 5),
                   (293, 33), (297, 64), (305, 2), (361, 0), (425, 129), (429, 129),
                   (605, 5), (689, 9), (757, 1), (885 + 100, 0xffffffff)]
        offsets.extend((28 + 4 * i, 0xffffffff) for i in range(7))
        for offset, value in offsets:
            with self.subTest(offset=offset):
                blob = sample()
                struct.pack_into('<I', blob, offset, value)
                with self.assertRaises(ValueError):
                    air.validate_blob(checksum(blob), blob[64:96].hex())

    def test_digest_key_and_trailing_bytes(self):
        for pos in (64, 96, 127, 285, 757, -1):
            blob = sample()
            key = blob[64:96].hex()
            blob[pos] ^= 1
            with self.assertRaises(ValueError):
                air.validate_blob(blob, key)
        blob = sample()
        with self.assertRaises(ValueError):
            air.validate_blob(blob, sample(2)[64:96].hex())
        blob += b'\0'
        struct.pack_into('<I', blob, 16, len(blob) - 128)
        with self.assertRaisesRegex(ValueError, 'table tail'):
            air.validate_blob(checksum(blob), blob[64:96].hex())


class Transport(unittest.TestCase):
    def test_plain_timestamp_echo_and_unrelated_rows(self):
        blob = sample()
        lines = [b'other shutdown telemetry\r\n', b'NX769J AIR eligible=2/2/2/1/1/1\r\n']
        for row in records(blob, 32):
            lines.extend([b'[  320.000123]: ' + row, row.replace(b'\r\n', b'\n')])
        lines += [b'NX769J AIR end sent=1 bytes=0\r\n']
        result = parse(lines)
        self.assertEqual(result.entries[32].content, blob)
        self.assertEqual(result.echoes, len(records(blob)))
        self.assertEqual((result.rejected, result.malformed), ({}, 0))
        self.assertNotIn(blob[64:96].hex(), str(result.summary()))

    def test_independent_damage_and_truncation(self):
        a, b = records(sample()), records(sample(2), 2)
        bad = [
            a[1:], a[:-1], [*a[:-1], a[-1].rstrip()], [a[0], *a[2:]],
            [a[0], a[2], a[1], *a[3:]], [b'junk' + a[0], *a[1:]],
            [a[0], a[1][:-4] + b'\r\n', *a[2:]],
            [a[0], a[1][:38] + b'\n', a[1][38:], *a[2:]],
            [*a[:-2], a[-2][:-2] + b'00\n', a[-1]],
            [a[0], a[1].replace(b'o=0 ', b'o=1 '), *a[2:]],
            [a[0], a[1].replace(b'o=0 ', b'o=00 '), *a[2:]],
            [a[0], a[1].replace(b'v=', b'v=X'), *a[2:]],
            [a[0].replace(sample()[64:96].hex().encode(), b'A' * 64), *a[1:]],
            [*a, records(sample(3))[0]], [*a, a[1].replace(b'4e4d4143', b'00000000')],
            [*a, b'NX769J AIRE i=1 broken\n'], [a[0], b'NX769J AIRD\n', *a[1:]],
        ]
        for j, sequence in enumerate(bad):
            with self.subTest(case=j):
                report = parse(b + sequence)
                self.assertEqual(list(report.entries), [2])
                self.assertIn(1, report.rejected)

    def test_unfinished_one_does_not_lose_complete_sibling(self):
        first = records(sample(4), 4)
        second = records(sample(5), 5)
        res = parse(first[:3] + second + first[3:-1])
        self.assertEqual(list(res.entries), [5])
        self.assertEqual(res.rejected[4], 'missing end')

    def test_joined_lines_do_not_survive_clean_echoes(self):
        a, b, c = records(sample()), records(sample(2), 2), records(sample(3), 3)
        result = parse(a + b + [a[1].rstrip() + b[1]] + c)
        self.assertEqual(set(result.rejected), {1, 2})
        self.assertEqual(list(result.entries), [3])

    def test_existing_and_duplicate_keys(self):
        item = sample()
        res = parse(records(item), previous=[item[64:96].hex()])
        self.assertFalse(res.entries)
        self.assertEqual(res.rejected[1], 'existing R295 entry')
        again = parse(records(item) + records(item, 2))
        self.assertEqual(set(again.rejected), {1, 2})
        self.assertFalse(again.entries)

    def test_bounds(self):
        for i in (0, 33, 101):
            self.assertFalse(parse(records(sample(), i)).entries)
        for n in (128, 65537):
            r = parse([b'NX769J AIRB i=1 k=' + b'a' * 64 + f' n={n}\n'.encode()])
            self.assertEqual(r.rejected[1], 'file limit')
        lines = []
        for i in range(1, 10):
            lines += records(sample(i, counts=(0, 0, 0, 0, 0, 0, 16162)), i)
        res = parse(lines)
        self.assertEqual(res.summary()['bytes'], 8 * 65533)
        self.assertEqual(res.rejected[9], 'capture limit')
        self.assertEqual(len(res.entries), 8)
        with self.assertRaisesRegex(ValueError, 'stream too large'):
            parse([b'X' * 65537])


class PrivateRun(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.capture = self.root / 'handset-cdc/shutdown.raw'
        self.capture.parent.mkdir()
        self.capture.write_bytes(b''.join(records(sample())))
        self.receipt = self.capture.with_name('record.json')
        self.profile = self.root / 'inputs/inputs.json'
        self.profile.parent.mkdir()
        self.good = dict(reason='complete', orderly_attempted=True, orderly_receipt=True)
        self.inputs = dict(air_capture=True, metal_profile='r272', hfs_mode='shadow',
                           shadow_grow=True, command='nx-air=1',
                           target='ios-27.0.1-24A446', members={'gpuaddon': air.R272})
        self.receipt.write_text(json.dumps(self.good))
        self.profile.write_text(json.dumps(self.inputs))

    def test_metadata_and_immutable_output(self):
        with patch.object(air, 'prior_keys', return_value=set()):
            report = air.inspect_capture(self.capture)
        out = self.root / 'private'
        self.assertFalse(out.exists())
        air.save_private(report, out)
        metadata = json.loads((out / 'manifest.json').read_bytes())
        self.assertEqual(metadata['shutdown_sha256'], sha256(self.capture.read_bytes()).hexdigest())
        row, = metadata['files']
        data = (out / row['file']).read_bytes()
        self.assertEqual(data, sample())
        self.assertEqual(row['key'], data[64:96].hex())
        self.assertEqual(row['sha256'], sha256(data).hexdigest())
        if os.name == 'posix':
            for f in (out, *out.iterdir()):
                self.assertFalse(stat.S_IMODE(f.stat().st_mode) & 0o077)
        with self.assertRaises(FileExistsError):
            air.save_private(report, out)
        with self.assertRaises(ValueError):
            air.save_private(air.Report(), self.root / 'bad')
        self.assertFalse((self.root / 'bad').exists())

    def test_wrong_scope(self):
        for key, value in [('air_capture', False), ('air_capture', 1), ('metal_profile', 'r245'),
                           ('command', ''), ('command', 'nx-air=1 nx-air=1'), ('shadow_grow', False),
                           ('hfs_mode', 'physical'), ('members', {}), ('target', 'other')]:
            self.profile.write_text(json.dumps(dict(self.inputs, **{key: value})))
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'R272 shadow'):
                air.inspect_capture(self.capture)
        self.profile.write_text(json.dumps(self.inputs))
        for key, value in [('orderly_receipt', False), ('reason', 'early'), ('orderly_attempted', 1)]:
            self.receipt.write_text(json.dumps(dict(self.good, **{key: value})))
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'orderly'):
                air.inspect_capture(self.capture)
        self.receipt.write_text(json.dumps(self.good))
        os.utime(self.receipt, (1, 1))
        with self.assertRaisesRegex(ValueError, 'orderly'):
            air.inspect_capture(self.capture)

    @unittest.skipUnless(os.name == 'posix', 'POSIX symlink fixture')
    def test_reject_links(self):
        link = self.root / 'linked'
        link.symlink_to(self.root / 'handset-cdc', target_is_directory=True)
        with self.assertRaises(ValueError):
            air.save_private(parse(records(sample())), link / 'out')
        self.capture.unlink()
        self.capture.symlink_to(self.receipt)
        with self.assertRaises(ValueError):
            air.inspect_capture(self.capture)

    @unittest.skipUnless(os.getenv('NX769J_AIR_ROLLBACK'), 'provide the R295 rollback directory')
    def test_pinned_catalog(self):
        old = air.prior_keys(Path(os.environ['NX769J_AIR_ROLLBACK']))
        self.assertEqual(len(old), 114)
        self.assertTrue(all(air.KEY.fullmatch(key) for key in old))


class IncrementalFixture:
    """Synthetic 31-entry input with the R344 size. Only these tests replace the two pins."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.capture = self.root / 'handset-cdc/shutdown.raw'
        self.primary = self.capture.with_name('cdc.raw')
        self.receipt = self.capture.with_name('record.json')
        self.profile = self.root / 'inputs/inputs.json'
        self.base = self.root / 'base' / header.INCLUDE
        self.out = self.root / 'merged'
        for f in self.capture, self.profile, self.base:
            f.parent.mkdir(mode=0o700)
        self.inputs = dict(air_capture=True, air_seed=True, air_incremental=True,
                           metal_profile='r272', hfs_mode='shadow', shadow_grow=True,
                           command='prefix=1 nx-air=3', target='ios-27.0.1-24A446',
                           members={'gpuaddon': air.R272})
        self.profile.write_text(json.dumps(self.inputs))
        self.original = sorted((sample(i + 100, counts=(0, 0, 0, 0, 0, 0, 1438 - int(i == 30)))
                                for i in range(31)), key=lambda b: b[64:96])
        packed = b''.join(self.original)
        self.assertEqual(len(packed), 205743)
        self.encoded = header.render(self.original)
        self.base.write_bytes(self.encoded)
        if os.name == 'posix':
            self.base.chmod(0o600)
        for key, value in [('BASE_INCLUDE_SHA256', self.encoded), ('BASE_NMAC_SHA256', packed)]:
            self.assertNotEqual(getattr(air, key), sha256(value).hexdigest())
            self.enterContext(patch.object(air, key, sha256(value).hexdigest()))
        self.lookup = self.enterContext(patch.object(air, 'prior_keys', return_value=set()))
        self.seed = b'NX769J AIR seed added=31 count=31 status=0\r\n'
        self.main = air.trace.BOOT_LEASE + b'[  36.551592]: ' + self.seed + self.seed
        self.items = [sample(1), sample(2), sample(3)]
        self.close()

    @staticmethod
    def wire(blobs):
        size = sum(map(len, blobs))
        n = len(blobs)
        start = f'NX769J AIR eligible=99/85/71/65/40/{n}\r\n'.encode()
        frames = b''.join(row for i, item in enumerate(blobs, 1) for row in records(item, i))
        end = f'NX769J AIR end sent={n} bytes={size}\r\n'.encode()
        return start, frames, end

    def close(self, *, main=None, data=None, **fields):
        main = self.main if main is None else main
        self.primary.write_bytes(main)
        self.capture.write_bytes(b''.join(self.wire(self.items)) if data is None else data)
        receipt = dict(reason='complete', orderly_attempted=True, orderly_receipt=True,
                       returned='test', bytes=len(main), rx={'bytes_read': len(main)})
        receipt.update(fields)
        self.receipt.write_text(json.dumps(receipt))

    def audit(self):
        return air.inspect_capture(self.capture, base_include=self.base)

    def merge(self):
        return header.generate(self.capture, None, self.out, base_include=self.base)


class IncrementalSeed(IncrementalFixture, unittest.TestCase):
    def test_exact_install_and_private_audit(self):
        report = self.audit()
        self.assertEqual(report.summary()['base_files'], 31)
        self.assertEqual(report.summary()['valid'], 3)
        self.assertEqual(report.base_blobs, tuple(self.original))
        self.assertNotIn(self.items[0][64:96].hex(), repr(report))
        with self.assertRaises(ValueError):
            air.save_private(report, self.out)
        self.assertFalse(self.out.exists())
        with self.assertRaisesRegex(ValueError, 'R272 shadow'):
            air.inspect_capture(self.capture)

    def test_strict_incremental_profile(self):
        for key, value in [('air_capture', False), ('air_seed', False), ('air_seed', 1),
                           ('air_incremental', False), ('air_incremental', 1), ('shadow_grow', False),
                           ('command', 'nx-air=1'), ('command', 'nx-air=2'),
                           ('command', 'nx-air=3 nx-air=3'), ('command', 'nx-air=1 nx-air=3'),
                           ('target', 'other'), ('hfs_mode', 'physical'), ('metal_profile', 'other'),
                           ('members', {'gpuaddon': '0' * 64})]:
            self.profile.write_text(json.dumps(dict(self.inputs, **{key: value})))
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, 'R272 shadow'):
                self.audit()
        self.profile.write_text('{"air_seed":false,' + json.dumps(self.inputs)[1:])
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            self.audit()
        self.lookup.assert_not_called()

    def test_real_main_stream_and_orderly_receipt_required(self):
        for fields in (dict(orderly_receipt=False), dict(orderly_attempted=False),
                       dict(reason='running'), dict(returned=''), dict(bytes=1),
                       dict(rx={'bytes_read': 1}), dict(rx={}), dict(rx='unknown')):
            self.close(**fields)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.audit()
        for main in (self.seed, air.trace.BOOT_LEASE, air.trace.BOOT_LEASE + self.seed,
                     self.main + self.main, self.main.replace(b'added=31', b'added=30'),
                     self.main.replace(b'count=31', b'count=32'),
                     self.main.replace(b'status=0', b'status=1', 1),
                     self.main + b'[  36.555555]: ' + self.seed,
                     self.main + b'NX769J WD RESET\r\n', self.main + b'panic(cpu 1)\r\n',
                     self.main + b'NX769J AIR seed'):
            self.close(main=main, data=self.main + b''.join(self.wire(self.items)))
            with self.subTest(main=len(main)), self.assertRaises(ValueError):
                self.audit()
        self.primary.unlink()
        with self.assertRaises(OSError):
            self.audit()
        self.lookup.assert_not_called()

    def test_frozen_snapshot_and_final_counts(self):
        start, frames, end = self.wire(self.items)
        for i, wire in enumerate((frames + end, start + frames, end + frames + start,
                                  start + end + frames, start + frames + end + frames,
                                  start + frames + start + end, start + frames + end[:-1],
                                  start + frames + end + air.trace.BOOT_LEASE,
                                  start + frames + end + b'panic(cpu 1)\r\n',
                                  start + frames + end + self.seed,
                                  start + frames + end + b'NX769J AIRBbroken\r\n',
                                  start.replace(b'/3\r', b'/2\r') + frames + end,
                                  start.replace(b'99/85', b'79/85') + frames + end,
                                  start + frames + end.replace(b'sent=3', b'sent=4'),
                                  start + frames + end.replace(b'bytes=', b'bytes=9'),
                                  start + frames.replace(b' o=96 ', b' o=95 ', 1) + end)):
            self.close(data=wire)
            with self.subTest(case=i), self.assertRaises(ValueError):
                self.audit()
        self.close(data=start + start + frames + end + end)
        self.assertEqual(len(self.audit().entries), 3)

    def test_base_and_capture_must_be_disjoint(self):
        for blobs in ([self.original[0]], [sample(1), sample(1)],
                      [sample(i) for i in range(33)]):
            self.close(data=b''.join(self.wire(blobs)))
            with self.subTest(n=len(blobs)), self.assertRaises(ValueError):
                self.audit()
        self.close()
        for item in (self.original[0], self.items[0]):
            self.lookup.return_value = {item[64:96].hex()}
            with self.assertRaises(ValueError):
                self.audit()
        self.assertFalse(self.out.exists())


if __name__ == '__main__':
    unittest.main()
