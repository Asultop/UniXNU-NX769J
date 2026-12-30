"""Synthetic host checks for the read-only 16 GiB pending journal planner."""
from pathlib import Path
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools'))
sys.path.insert(0, str(ROOT/'scripts'))
import nx769j_hfs_pending as pending
from test_nx769j_hfs_checkpoint import fixture

CXX = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
P = pending.PAGE
L = pending.JOURNAL


def checksum(data):
    x = 0
    for b in data:
        x = ((x << 8) ^ (x + b)) & 0xffffffff
    return (~x) & 0xffffffff


def record(*entries, seq=1, order='<', flags=3, width=P):
    payload = b''.join(data for _, data in entries)
    head = bytearray(width)
    struct.pack_into(order+'HHIII', head, 0, width // 16 - 1, len(entries)+1,
                     width + len(payload), 0, flags)
    struct.pack_into(order+'I', head, 28, seq)
    for i, (target, data) in enumerate(entries, 1):
        struct.pack_into(order+'qiI', head, 16+16*i, target, len(data),
                         checksum(data) if target != -1 else 0)
    struct.pack_into(order+'I', head, 8, checksum(head[:32]))
    return head + payload


def media(committed=b'', trailing=b'', start=P, order='<', sector=P, width=P):
    raw = bytearray(fixture(order, sector=sector))
    log = bytearray(L)
    pos = sector if start == L else start
    for data in (committed, trailing):
        first = min(len(data), L - pos)
        log[pos:pos+first] = data[:first]
        log[sector:sector+len(data)-first] = data[first:]
        pos = sector + (pos - sector + len(data)) % (L - sector)
    end = sector + (start - sector + len(committed)) % (L - sector)
    struct.pack_into(order+'IIQQQIIII', log, 0, 0x4a4e4c78, 0x12345678, start, end,
                     L, width, 0, sector, 99)
    struct.pack_into(order+'I', log, 36, checksum(log[:44]))
    raw[3*P:4*P] = log[:P]
    return bytes(raw), bytes(log)


@unittest.skipUnless(CXX, 'C++17 compiler required')
class Pending(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.exe = Path(tmp.name)/'pending.exe'
        subprocess.run([CXX, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2',
                        ROOT/'tools/nx769j_hfs_pending.cpp', '-o', cls.exe], check=True)

    def plan(self, checkpoint, log):
        return pending.analyze(checkpoint, log, self.exe)

    def test_empty_ring_never_scans_stale_records(self):
        cp, log = media(trailing=record((2900, bytes(P))), start=L)
        result = self.plan(cp, log)
        self.assertTrue(result['clean'])
        self.assertFalse(result['dirty'] or result['reads'] or result['entries'])
        self.assertEqual(result['scan_stop'], 'empty')
        cp = bytearray(cp)
        struct.pack_into('>I', cp, 1028, 0x80002000)
        self.assertFalse(self.plan(bytes(cp), log)['clean'])

    def test_ring_wrap_full_and_partial_capture(self):
        for order in ('<', '>'):
            with self.subTest(order=order):
                a = record((2500, b'x'*(2*P)), (-1, b'k'*P), order=order, seq=11)
                b = record((2501, b'y'*(2*P)), (3000, b'z'*P), order=order, seq=12)
                cp, log = media(a+b, start=L-2*P, order=order)
                plan = self.plan(cp, log)
                self.assertEqual(plan, self.plan(cp, log[P:]))
                self.assertEqual(plan['reads'], [
                    dict(lba=pending.FIRST+2500, offset=2500, sectors=3),
                    dict(lba=pending.FIRST+3000, offset=3000, sectors=1)])
                self.assertEqual((plan['lists'], plan['entries'], plan['killed']), (2, 3, 1))
                self.assertEqual(plan['preimage_bytes'], 4*P)
                self.assertTrue(plan['dirty'])
                self.assertFalse(plan['clean'] or plan['writes'] or plan['authorizes_write'] or plan['replayed'])

    def test_wrapped_list_header_and_small_sector_units(self):
        # First 512 bytes of the split journal already live in the checkpoint.
        a = record((3001*8-1, b'a'*1024), width=2*P)
        cp, log = media(a, start=L-P, sector=512, width=2*P)
        plan = self.plan(cp, log[P:])
        self.assertEqual(plan['reads'], [dict(offset=3000, lba=pending.FIRST+3000, sectors=2)])
        self.assertEqual(plan['sector'], 512)

    def test_post_end_continuation_then_new_transaction(self):
        a = record((3000, bytes(P)), seq=88)
        b = record((4000, bytes(P)), seq=88, flags=1)
        c = record((4001, bytes(P)), seq=89)
        stale = record((7000, bytes(P)), seq=7)
        cp, log = media(a, b+c+stale)
        result = self.plan(cp, log)
        self.assertEqual((result['extra_lists'], result['transactions'], result['last_sequence']),
                         (2, 2, 89))
        self.assertEqual(result['scan_stop'], 'past-end-sequence')
        self.assertEqual(result['effective_end'], P+len(a+b+c))
        self.assertEqual(result['preimage_pages'], 3)
        self.assertEqual(result['reads'][-1]['offset'], 4000)
        self.assertEqual(result['reads'][-1]['sectors'], 2)

    def test_old_sequence_at_end_is_not_a_target(self):
        a = record((2800, bytes(P)), seq=1)
        cp, log = media(a, record((2900, bytes(P)), seq=0))
        result = self.plan(cp, log)
        self.assertEqual((result['scan_stop'], result['entries']), ('past-end-zero-sequence', 1))

    def test_projected_admission_and_already_saved_pages(self):
        first = bytearray(fixture()[:P])
        struct.pack_into('>I', first, 1024 + 48, 3500000)
        rec = record((0, first), (pending.BLOCKS-1, fixture()[-P:]), (3100, bytes(P)))
        result = self.plan(*media(rec))
        self.assertEqual(result['covered_pages'], [0, pending.BLOCKS-1])
        self.assertEqual((result['projected_free'], result['preimage_pages']), (3500000, 1))
        first[1024+104] ^= 1
        with self.assertRaisesRegex(ValueError, 'primary'):
            self.plan(*media(record((0, first))))

    def test_pinned_layout_and_writer(self):
        cp, log = media(record((3100, bytes(P))))
        for offset in (1024+8, 1024+104, P, 2*P, 3*P+36, 5*P-1, 6*P-1024):
            with self.subTest(offset=offset):
                bad = bytearray(cp)
                bad[offset] ^= 1
                with self.assertRaises(ValueError):
                    self.plan(bytes(bad), log)

    def test_bad_count_size_cycle_and_unsafe_destination(self):
        for target, length in ((-2, P), (pending.BLOCKS, P), (pending.BLOCKS-1, P+512),
                               (25, 2*P), (26, P), (2073, P), (3000, 0)):
            with self.subTest(target=target, length=length), self.assertRaises(ValueError):
                self.plan(*media(record((target, bytes(length)))))
        for offset, fmt, value in ((0, 'H', 300), (2, 'H', 0), (2, 'H', 256),
                                   (4, 'i', -1), (4, 'i', 0), (4, 'i', 3*P),
                                   (12, 'I', 8), (40, 'i', -1), (40, 'i', 512)):
            rec = record((3200, bytes(P)))
            struct.pack_into('<'+fmt, rec, offset, value)
            struct.pack_into('<I', rec, 8, 0)
            struct.pack_into('<I', rec, 8, checksum(rec[:32]))
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                self.plan(*media(rec))

    def test_bad_committed_and_extra_payloads(self):
        a = record((3200, bytes(P)), seq=1)
        b = record((3300, bytes(P)), seq=5)
        with self.assertRaisesRegex(ValueError, 'sequence'):
            self.plan(*media(a+b))
        a[8] ^= 1
        with self.assertRaisesRegex(ValueError, 'block list checksum'):
            self.plan(*media(a))
        a[8] ^= 1
        a[-1] ^= 1
        with self.assertRaisesRegex(ValueError, 'payload checksum'):
            self.plan(*media(a))
        with self.assertRaisesRegex(ValueError, 'payload checksum'):
            self.plan(*media(record((3200, bytes(P)), seq=1), a))

    def test_length_and_header_binding(self):
        cp, log = media()
        for bad in (log[:-1], log+b'x', log[P:-1], bytes(P)+log[P:]):
            with self.assertRaises(ValueError):
                self.plan(cp, bad)
        with self.assertRaises(ValueError):
            self.plan(cp[:-1], log)

    def test_cli_plan_only(self):
        cp, log = media(record((3000, bytes(P))))
        with tempfile.TemporaryDirectory() as tmp:
            snapshot, tail = Path(tmp)/'checkpoint.bin', Path(tmp)/'tail.bin'
            snapshot.write_bytes(cp)
            tail.write_bytes(log[P:])
            result = subprocess.run([sys.executable, '-B', ROOT/'tools/nx769j_hfs_pending.py',
                                     '--checkpoint', snapshot, '--journal', tail, '--checker', self.exe],
                                    capture_output=True, check=True)
            expected = self.plan(cp, log)
            self.assertEqual(json.loads(result.stdout), expected)
            self.assertEqual(result.stdout, pending.render(expected))
            self.assertEqual(set(Path(tmp).iterdir()), {snapshot, tail})
            self.assertEqual(snapshot.read_bytes(), cp)
            self.assertEqual(tail.read_bytes(), log[P:])


if __name__ == '__main__':
    unittest.main()
