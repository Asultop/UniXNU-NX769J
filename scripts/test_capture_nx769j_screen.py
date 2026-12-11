import importlib.util
import io
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zlib

spec = importlib.util.spec_from_file_location('capture', Path(__file__).with_name('capture-nx769j-screen.py'))
screen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(screen)
TOKEN = b'0123abcd'


def record(offset, data, token=TOKEN):
    return b'\r\nNXSHOT1 %s %08x %08x\r\n' % (token, offset, zlib.crc32(data)) + data


class Link(io.BytesIO):
    def __init__(self, wire, block=4091):
        super().__init__(wire)
        self.in_waiting = block
        self.requests = []

    def write(self, data):
        self.requests.append(data)
        return len(data)


class ScreenTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which('cc') or shutil.which('gcc'), 'C compiler required for board encoder')
    def test_board_encoder_to_host(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / 'fixture.exe'
            subprocess.run([shutil.which('cc') or shutil.which('gcc'), '-O2', '-std=c11', '-I',
                            str(root/'package/usb'), str(root/'package/tests/Nx769jShotFixture.c'), '-o', str(exe)], check=True)
            wire = subprocess.check_output([str(exe)])
        result = screen.receive(Link(wire), TOKEN)
        for y in (0, 255, 256, screen.HEIGHT - 1):
            row = b''.join(bytes([x & 255, y & 255, 0x23]) for x in range(screen.WIDTH))
            self.assertEqual(result[y*len(row):(y+1)*len(row)], row)

    def test_panel_to_png(self):
        row = bytes(range(256)) * 13 + bytes(range(screen.WIDTH * 3 % 256))
        pixels = row * screen.HEIGHT
        self.assertEqual(len(pixels), screen.WIDTH * screen.HEIGHT * 3)
        wire = b'console...' + record(0, b'old', b'deadbeef') + b''.join(
            b'kernel log\n' + record(off, pixels[off: off + screen.CHUNK])
            for off in range(0, len(pixels), screen.CHUNK))
        link = Link(wire)
        result = screen.receive(link, TOKEN)
        self.assertEqual(link.requests, [b'NX769J SHOT1 0123abcd\n'])
        self.assertEqual(result, pixels)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'frame.png'
            screen.save_png(path, result)
            raw = path.read_bytes()
            self.assertEqual(raw[:8], b'\x89PNG\r\n\x1a\n')
            chunks, pos = {}, 8
            while pos < len(raw):
                n, kind = struct.unpack_from('>I4s', raw, pos)
                data = raw[pos+8:pos+8+n]
                self.assertEqual(struct.unpack_from('>I', raw, pos+8+n)[0], zlib.crc32(kind + data))
                chunks[kind] = data
                pos += n + 12
            self.assertEqual(struct.unpack('>IIBBBBB', chunks[b'IHDR']), (1116, 2480, 8, 2, 0, 0, 0))
            self.assertEqual(zlib.decompress(chunks[b'IDAT']), (b'\0' + row) * screen.HEIGHT)
            with self.assertRaises(ValueError):
                screen.save_png(path, result[:-1])
            self.assertEqual(path.read_bytes(), raw)

    def test_fragmented_binary_and_log(self):
        data = b'\r\nNXSHOT1 0123abcd ' * 3
        with patch.object(screen, 'WIDTH', len(data)//3), patch.object(screen, 'HEIGHT', 1):
            self.assertEqual(screen.receive(Link(record(0, data), 1), TOKEN), data)

    def test_reject_corruption_and_gaps(self):
        chunk = bytes(screen.CHUNK)
        for wire, reason in [(record(0, chunk)[:-1] + b'x', 'CRC'), (record(1, chunk), 'order'),
                             (record(0, chunk) * 2, 'order')]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                screen.receive(Link(wire), TOKEN)

    def test_notready_and_incomplete(self):
        with self.assertRaisesRegex(RuntimeError, 'not ready'):
            screen.receive(Link(b'\r\nNXSHOT1 0123abcd NOTREADY\r\n', 1), TOKEN)
        with self.assertRaises(TimeoutError):
            screen.receive(Link(record(0, bytes(screen.CHUNK))[:-1]), TOKEN, .02)


if __name__ == '__main__':
    unittest.main()
