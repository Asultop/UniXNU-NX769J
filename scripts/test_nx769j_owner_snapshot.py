"""Exercise the offline metadata and double-read gates without device access."""
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import nx769j_owner_snapshot as snap


def tables(overlap=False, backup_start=snap.LAST-4):
    entries = bytearray(4096)
    for i, (name, first, last) in enumerate((
            ('userdata', 1024, snap.UNIXNU[0]-1), ('unixnu', *snap.UNIXNU),
            ('test', 32, 1024 if overlap else 34))):
        at = i*128
        entries[at] = i+1
        struct.pack_into('<QQ', entries, at+32, first, last)
        text = name.encode('utf-16le')
        entries[at+56:at+56+len(text)] = text

    def header(current, peer, start):
        h = bytearray(4096)
        struct.pack_into('<8sIIIIQQQQ', h, 0, b'EFI PART', 65536, 92, 0, 0,
                         current, peer, 6, snap.LAST-5)
        struct.pack_into('<QIII', h, 72, start, 32, 128, zlib.crc32(entries))
        struct.pack_into('<I', h, 16, zlib.crc32(h[:92]))
        return h

    return (header(1, snap.LAST, 2)+entries,
            entries+bytes(3*4096)+header(snap.LAST, 1, backup_start))


def nxsb():
    h = bytearray(4096)
    h[72:88] = snap.CONTAINER
    struct.pack_into('<4sIQ', h, 32, b'NXSB', 4096, snap.COUNT)
    struct.pack_into('<Q', h, 16, 27567)
    struct.pack_into('<Q', h, 0, snap.provision.fletcher64(h[8:]))
    return h


class Snapshot(unittest.TestCase):
    def test_window(self):
        plan = snap.plan()
        self.assertEqual(plan[0][0], 120856320)
        self.assertEqual(sum(plan[-1]), 121904896)
        self.assertEqual(sum(n for _, n in plan), 1048576)
        for (start, n), (next_start, _) in zip(plan, plan[1:]):
            self.assertEqual(start+n, next_start)

    def test_gpt(self):
        a, b = tables()
        snap.validate_tables(a, b)
        for k in (16, 40, 4096, 8191):
            bad = a.copy()
            bad[k] ^= 1
            with self.assertRaises(ValueError):
                snap.validate_tables(bad, b)
        with self.assertRaisesRegex(ValueError, 'overlap'):
            snap.validate_tables(*tables(overlap=True))
        with self.assertRaises(ValueError):
            snap.validate_tables(a, b[:-1])

    def test_backup_layout(self):
        for start in (snap.LAST-1, snap.LAST-5, 2):
            with self.assertRaisesRegex(ValueError, 'GPT array'):
                snap.validate_tables(*tables(backup_start=start))
        a, b = tables()
        b[0] ^= 1
        with self.assertRaisesRegex(ValueError, 'GPT table CRC'):
            snap.validate_tables(a, b)
        b[-4096+16] ^= 1
        with self.assertRaisesRegex(ValueError, 'GPT header CRC'):
            snap.validate_tables(a, b)

    def test_container(self):
        h = nxsb()
        self.assertEqual(snap.validate_container(h), 27567)
        for offset in (0, 32, 36, 40, 72, 4095):
            bad = h.copy()
            bad[offset] ^= 1
            with self.assertRaises(ValueError):
                snap.validate_container(bad)

    def test_double_read(self):
        primary, backup = tables()
        for fault in ('', 'short', 'different', 'gpt'):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as td:
                out = Path(td)

                def read(label, lba, count):
                    if lba == 1:
                        data = primary
                    elif lba == snap.LAST-4:
                        self.assertEqual(count, 5)
                        data = backup
                    else:
                        self.assertEqual(lba, snap.FIRST)
                        data = nxsb()+bytes(4096*(count-1))
                    if label == 'verify-00' and fault == 'different':
                        data[-1] ^= 1
                    if label == 'verify-00' and fault == 'short':
                        data = data[:-1]
                    if label == 'after-primary' and fault == 'gpt':
                        data = data[:-1]
                    (out/label).mkdir()
                    path = out/label/'data.bin'
                    path.write_bytes(data)
                    return path

                with mock.patch.object(snap, 'plan', return_value=[(snap.FIRST, 2)]):
                    if fault:
                        with self.assertRaises(ValueError):
                            snap.snapshot(out, read)
                        self.assertFalse((out/'snapshot.json').exists())
                    else:
                        record = snap.snapshot(out, read)
                        self.assertEqual(record['copies'][0], record['copies'][1])
                        self.assertEqual(record['writes'], [])
                        clone = out/'clone.raw'
                        self.assertEqual(snap.assemble(out, clone), record['copies'][0]['sha256'])
                        self.assertEqual(clone.read_bytes(), (out/'copy-00/data.bin').read_bytes())
                        with self.assertRaisesRegex(ValueError, 'destination exists'):
                            snap.assemble(out, clone)
                        with (out/'verify-00/data.bin').open('r+b') as f:
                            f.write(b'bad')
                        with self.assertRaisesRegex(ValueError, 'local copies differ'):
                            snap.assemble(out, out/'bad.raw')
                        self.assertFalse((out/'bad.raw').exists())
