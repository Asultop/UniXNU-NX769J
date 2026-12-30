"""Exercise incremental GOP decoding with synthetic CDC files only."""
import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

import nx769j_gop_live as live
import nx769j_gop_preview as gop


def write_sample(frame, dest):
    name = f'{frame.sequence}.rgb565'
    live.atomic(dest / name, frame.pixels[:2])
    return name


def row(seq=1, *, version=3, y=0, count=None, copy=None, us=None, color=0xf800):
    width, height = gop.GEOMETRY[version]
    count = height - y if count is None else count
    copy = seq + 8 if copy is None else copy
    us = seq * 1000000 + 321 if us is None else us
    encoded = struct.pack('<HH', width, color)
    header = struct.pack('<IIQII', seq, copy, us, y, count)
    if version >= 3:
        header += struct.pack('<II', width, height)
    crc = zlib.crc32(header + encoded)
    return f'NX769J FB V{version} {seq} {copy} {us} {y} {count} {crc:08x} {encoded.hex()}\n'.encode()


def mini(y, *, seq=1, copy=42, us=5_000_000_012, color=None):
    raw = struct.pack('<H', y if color is None else color) * 144
    header = struct.pack('<8I', seq, copy, us & 0xffffffff, us >> 32, y, 1, 144, 320)
    crc = zlib.crc32(header + raw)
    return f'NX769J MINI V1 {seq} {copy} {us} {y} {crc:08x} {raw.hex()}\n'.encode()


class Staging(unittest.TestCase):
    def setUp(self):
        self.frames, self.staging = [], []
        self.stream = live.Stream(self.frames.append, mini_publish=self.staging.append)

    def test_interleaving_grouped_gop_and_reordered_mini(self):
        packet = mini(17)
        ack = b'\r\nNX769J WD ACK 01234567\r\n'
        data = (gop.BOOT_LEASE + row(count=4) + packet[:178] + ack + packet[178:] +
                b''.join(mini(i) for i in reversed(range(1, 320))) + row(y=4))
        for start in range(0, len(data), 197):
            self.stream.feed(data[start:start+197])
        self.assertEqual(self.frames, list(gop.captures(data)))
        self.assertFalse(self.staging)
        self.assertIsNone(self.stream.mini.status(6000, False))
        self.stream.feed(mini(0) + mini(0))
        self.stream.finish()
        frame, = self.staging
        self.assertEqual((frame.width, frame.height, frame.us), (144, 320, 5_000_000_012))
        self.assertEqual(frame.pixels, b''.join(struct.pack('<H', i) * 144 for i in range(320)))
        self.assertEqual(self.stream.mini.status(5001, True)['age'], 1)

    def test_invalid_rows_cannot_replace_gop_or_advance_sequence(self):
        valid = mini(0)
        broken = [valid[:-3] + b'f0\n', valid[:-3] + b'\n', valid[:-1] + b'00\n',
                  valid.replace(b' 1 ', b' 0 ', 1), valid.replace(b' 42 ', b' 0 '),
                  valid.replace(b' 1 ', b' 4294967296 ', 1), valid.replace(b' 42 ', b' 4294967296 '),
                  valid.replace(b'5000000012', b'18446744073709551616'), mini(320),
                  valid.replace(b' 42 ', b' 43 '), mini(1, color=0xf8aa).upper()]
        self.stream.feed(gop.BOOT_LEASE + b''.join(broken) + row())
        self.assertEqual(self.stream.mini.bad_rows, len(broken))
        self.assertEqual(self.stream.mini.sequence, 0)
        self.stream.feed(b''.join(mini(i) for i in range(1, 320)))
        # An unfinished frame and two conflicting partial frames cannot block the next one.
        self.stream.feed(mini(0, seq=2) + mini(0, seq=2, color=7) +
                         mini(0, seq=3) + mini(1, seq=3, copy=43) + row(2))
        self.stream.feed(b''.join(mini(i, seq=4) for i in range(320)))
        self.stream.finish()
        self.assertEqual([f.sequence for f in self.frames], [1, 2])
        self.assertEqual([f.sequence for f in self.staging], [4])
        self.assertEqual(self.stream.mini.dropped, 3)

    def test_independent_index_and_incomplete_last_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / 'cdc.raw'
            raw.write_bytes(gop.BOOT_LEASE + row() + b''.join(mini(i) for i in range(319)))
            index = root / 'live/mini/index.json'
            steps = iter([1, 2])

            def append(_):
                if next(steps) == 1:
                    self.assertFalse(index.exists())
                    with raw.open('ab') as f:
                        f.write(mini(319))
                else:
                    self.assertFalse(json.loads(index.read_bytes())['finished'])
                    with raw.open('ab') as f:
                        f.write(mini(0, seq=2) + row(2) + b'[ 5001.000012]: end\n')
                    (root / 'record.json').write_text('{}')

            with patch.object(live.time, 'sleep', side_effect=append):
                gop_index = live.follow(root, render=write_sample)
            self.assertEqual(gop_index['seq'], 2)
            self.assertNotIn('source', gop_index)
            self.assertEqual((root / 'live/1.rgb565').read_bytes(), b'\0\xf8')
            info = json.loads(index.read_bytes())
            self.assertTrue(info['finished'])
            self.assertEqual((info['source'], info['seq'], info['copy'], info['dropped']),
                             ('staging', 1, 42, 1))
            self.assertEqual((index.parent / info['file']).read_bytes(), b'\0\0')


class Incremental(unittest.TestCase):
    def setUp(self):
        self.frames = []
        self.stream = live.Stream(self.frames.append)

    def test_bytewise_lease_observer_crc_and_final_line(self):
        data = row(count=1)
        ack = b'\r\nNX769J WD ACK 01abcdef\r\n'
        raw = b'prelude' + gop.BOOT_LEASE + data[:-5] + ack + data[-5:] + row(y=1).rstrip()
        for byte in raw:
            self.stream.feed(bytes([byte]))
        self.assertFalse(self.frames)
        self.stream.finish()
        self.assertEqual(self.frames, list(gop.captures(raw)))
        self.assertFalse(self.stream.status()['usb_sending'])
        with self.assertRaises(ValueError):
            self.stream.feed(b'\n')

    def test_clock_stall_and_incomplete_transfer(self):
        with patch.object(live.time, 'monotonic', return_value=20):
            self.stream.feed(gop.BOOT_LEASE + row() + b'[  4.100321]: event\n' + row(2, count=7))
            info = self.stream.status()
        self.assertEqual((info['seq'], info['copy'], info['sample_us'], info['age']), (1, 9, 1000321, 3.1))
        self.assertTrue(info['usb_sending'])
        self.assertEqual((info['incoming']['seq'], info['incoming']['rows']), (2, 7))
        with patch.object(live.time, 'monotonic', return_value=23):
            self.assertFalse(self.stream.status()['usb_sending'])
        self.stream.finish()
        self.assertEqual(self.stream.status()['incomplete'], [2])
        self.assertEqual([f.sequence for f in self.frames], [1])

    def test_skipped_sequence_and_reordered_duplicate_rows(self):
        top = row(3, version=2, count=2)
        rest = row(3, version=2, y=2)
        self.stream.feed(gop.BOOT_LEASE + row(version=2, count=1) + rest + rest + top + top)
        self.stream.finish()
        self.assertEqual(self.stream.status()['incomplete'], [1])
        self.assertEqual([f.sequence for f in self.frames], [3])
        self.assertEqual(self.frames[0].width, gop.V2_WIDTH)

    def test_corrupt_or_ambiguous_streams(self):
        first = row(count=2)
        dropped = b'\r\nNX769J EARLY dropped=1\r\n'
        for invalid in (first.replace(b'f8', b'fa'), first + row(y=1),
                        first + row(y=2, copy=12), first + row(y=2, us=4),
                        first + row(color=3), first + row(version=2),
                        first + gop.BOOT_LEASE, row(2) + row(1),
                        row() + row(2, copy=9), row() + row(2, us=1),
                        row() + row(color=0), first[:-5] + dropped + first[-5:]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                stream = live.Stream(lambda frame: 'test.png')
                stream.feed(gop.BOOT_LEASE + invalid)
                stream.finish()
        with self.assertRaises(ValueError):
            self.stream.finish()

    @unittest.skipUnless(importlib.util.find_spec('PIL'), 'PNG test requires Pillow')
    def test_reference_rgb565_all_patterns(self):
        from PIL import Image
        packed = struct.pack('<65536H', *range(65536))
        frame = gop.Frame(1, 9, 1000321, 256, 256, packed)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / live.thumbnail(frame, Path(tmp))
            self.assertEqual(path.name, '01-1000ms.png')
            with Image.open(path) as image:
                self.assertEqual(image.tobytes(), gop.rgb888(packed))

    def test_follow_drains_last_append_and_preserves_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            raw = directory / 'cdc.raw'
            raw.write_bytes(gop.BOOT_LEASE + row(count=1))
            index = directory / 'live/index.json'

            def append(_):
                self.assertTrue(json.loads(index.read_bytes())['usb_sending'])
                with raw.open('ab') as f:
                    f.write(row(y=1) + b'[  3.000321]: final\n')
                (directory / 'record.json').write_text('{}')

            with patch.object(live.time, 'sleep', side_effect=append):
                result = live.follow(directory, render=write_sample)
            self.assertEqual(json.loads(index.read_bytes()), result)
            self.assertTrue(result['finished'])
            self.assertEqual(result['age'], 2)
            self.assertEqual((index.parent / result['file']).read_bytes(), b'\x00\xf8')

    def test_retry_and_cleanup_when_reader_holds_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'index.json'
            target.write_bytes(b'old')
            replace = live.os.replace

            def retry(source, dest):
                if mocked.call_count == 1:
                    raise PermissionError
                replace(source, dest)

            with patch.object(live.os, 'replace', side_effect=retry) as mocked:
                live.atomic(target, b'new')
            self.assertEqual(target.read_bytes(), b'new')
            with patch.object(live.os, 'replace', side_effect=PermissionError), \
                    patch.object(live.time, 'sleep'), self.assertRaises(PermissionError):
                live.atomic(target, b'bad')
            self.assertEqual(target.read_bytes(), b'new')
            self.assertEqual(list(Path(tmp).iterdir()), [target])

    def test_bad_crc_never_publishes_new_pixels(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            raw = directory / 'cdc.raw'
            raw.write_bytes(gop.BOOT_LEASE + row() + row(2).replace(b'f8\n', b'f9\n'))
            with self.assertRaisesRegex(ValueError, 'Bad CRC'):
                live.follow(directory, replay=True, render=write_sample)
            info = json.loads((directory / 'live/index.json').read_bytes())
            self.assertIn('Bad CRC', info['error'])
            self.assertEqual(info['seq'], 1)
            self.assertFalse(info['finished'])
            self.assertFalse((directory / 'live/2.rgb565').exists())

    def test_waiting_for_collector_does_not_claim_fresh_directory(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / 'handset-cdc'
            with self.assertRaises(FileNotFoundError):
                live.follow(directory, timeout=0, render=write_sample)
            self.assertFalse(directory.exists())

            def start_capture(_):
                directory.mkdir()
                (directory / 'cdc.raw').write_bytes(gop.BOOT_LEASE + row())
                (directory / 'record.json').write_text('{}')

            with patch.object(live.time, 'sleep', side_effect=start_capture):
                info = live.follow(directory, render=write_sample)
            self.assertTrue(info['finished'])
            self.assertTrue((directory / 'live' / info['file']).is_file())

    def test_open_capture_timeout_does_not_announce_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / 'cdc.raw').write_bytes(gop.BOOT_LEASE + row() + row(2, count=5))
            with self.assertRaises(TimeoutError):
                live.follow(directory, timeout=0, render=write_sample)
            info = json.loads((directory / 'live/index.json').read_bytes())
            self.assertEqual((info['seq'], info['incoming']['seq']), (1, 2))
            self.assertFalse(info['finished'] or info['usb_sending'])
            self.assertIn('still open', info['error'])


if __name__ == '__main__':
    unittest.main()
