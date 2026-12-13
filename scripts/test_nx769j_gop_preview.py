"""D94AP post-copy preview transport and integrity tests."""
import contextlib
import io
import struct
import unittest
import zlib

from nx769j_cdc_boot import BOOT_LEASE
from nx769j_gop_preview import HEIGHT, WIDTH, previews, rgb888


def line(seq=1, copy=4, y=0, color=0xf800):
    raw = struct.pack('<H', color) * WIDTH
    crc = zlib.crc32(struct.pack('<III', seq, copy, y) + raw)
    return f'\nNX769J FB {seq} {copy} {y} {crc:08x} {raw.hex()}\n'.encode()


class PreviewTests(unittest.TestCase):
    def test_ack_mid_row_and_duplicates(self):
        rows = b''.join(line(y=i) for i in reversed(range(HEIGHT))) + line()
        raw = BOOT_LEASE + rows[:97] + b'\r\nNX769J WD ACK a0b1c2d3\r\n' + rows[97:]
        self.assertEqual(list(previews(raw)), [(1, 4, b'\x00\xf8' * WIDTH * HEIGHT)])
        self.assertEqual(rgb888(bytes.fromhex('00f8e0071f00')), bytes.fromhex('ff000000ff000000ff'))

    def test_rejects_mixed_frames_bad_pixels_and_bad_metadata(self):
        for invalid in (line(copy=5), line(color=1), line(y=HEIGHT), line().replace(b' 4 ', b' 3 ', 1),
                        line()[:-3] + b'00\n', line()[:-2] + b'\n', BOOT_LEASE):
            with self.assertRaises(ValueError):
                list(previews(BOOT_LEASE + line() + invalid))
        with self.assertRaises(ValueError):
            list(previews(line()))

    def test_incomplete_frame_not_published(self):
        raw = BOOT_LEASE + line() + b''.join(line(seq=2, copy=7, y=i) for i in range(HEIGHT))
        with contextlib.redirect_stdout(io.StringIO()):
            complete = list(previews(raw))
        self.assertEqual([(seq, copy) for seq, copy, _ in complete], [(2, 7)])
