import hashlib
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
    def test_console_discovery_uses_paired_composite_ports(self):
        item = type('Port', (), {'device': 'COM31'})()
        with patch('serial.tools.list_ports.comports', return_value=[item]), \
                patch.object(screen, 'paired_ports', return_value=[item]) as paired, \
                patch.object(screen, 'is_console', return_value=True):
            self.assertEqual(screen.console_ports('com31'), [item])
            paired.assert_called_once()
            self.assertEqual(screen.console_ports('COM30'), [])

    def test_record_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(screen, 'WIDTH', 3), patch.object(screen, 'HEIGHT', 1), \
                patch.object(screen, 'CHUNK', 6):
            console = Path(tmp) / 'boot.cdc'
            console.write_bytes(b'\xffconsole\r\n')
            shot = console.with_name('screen.cdcshot')
            digest = hashlib.sha256(console.read_bytes()).hexdigest().encode('ascii')
            header = b'NXSHOT1 ' + digest + b' ' + TOKEN + b'\n'
            wire = b'text' + record(0, b'abcdef') + b'\r\ntrace\n' + record(6, b'ghi')
            link = Link(wire, block=1)
            self.assertEqual(screen.receive_recorded(link, TOKEN, shot, digest), b'abcdefghi')
            self.assertEqual(link.requests, [b'NX769J SHOT1 0123abcd\n'])
            self.assertEqual(shot.read_bytes(), header + wire)
            reply_console = bytearray()
            self.assertEqual(screen.verify_sidecar(console, shot, console_out=reply_console), b'abcdefghi')
            self.assertEqual(reply_console, b'text\n\r\ntrace\n\n')
            with self.assertRaises(FileExistsError):
                screen.receive_recorded(link, TOKEN, shot, digest)
            self.assertEqual(len(link.requests), 1)
            bad = [(b'\x89PNG\r\n\x1a\n', 'header'),
                   (header[:-1] + b' \n' + wire, 'header'),
                   (header.replace(TOKEN, b'deadbeef') + wire, 'token'),
                   (header + record(0, b'abcdef', b'deadbeef') + wire, 'token'),
                   (header + wire + record(6, b'ghi'), 'last screenshot'),
                   (header + wire[:-1], 'Truncated'),
                   (header + wire[:-1] + b'x', 'CRC'),
                   (header + wire.replace(b'00000006 ', b'00000007 '), 'order'),
                   (header + record(0, b'abcdef') + wire, 'order'),
                   (header + b'\r\nNXSHOT1 ' + TOKEN + b' NOTREADY\r\n', 'not ready')]
            for invalid, message in bad:
                shot.write_bytes(invalid)
                with self.subTest(message=message), self.assertRaisesRegex((ValueError, RuntimeError), message):
                    screen.verify_sidecar(console, shot)
            shot.write_bytes(header + wire)
            console.write_bytes(b'\xffconsole\n')
            with self.assertRaisesRegex(ValueError, 'does not match'):
                screen.verify_sidecar(console, shot)

    def test_feed_on_same_link_not_in_pixels(self):
        ack = b'\r\nNX769J WD ACK 1234abcd\r\n'
        pixels = ack + b'X' * (60 - len(ack))
        with patch.object(screen, 'WIDTH', 20), patch.object(screen, 'HEIGHT', 1), \
                patch.object(screen, 'CHUNK', 30), patch('secrets.token_hex', return_value='1234abcd'), \
                patch('time.monotonic', return_value=1) as clock:
            class Slow(Link):
                def write(self, data):
                    if b'SHOT1' in data:
                        clock.return_value = 5
                    return super().write(data)

                def read(self, n):
                    data = super().read(n)
                    if not data:
                        clock.return_value += 10
                    return data

            link = Slow(ack + record(0, pixels[:30]) + ack + record(30, pixels[30:]), block=1)
            self.assertEqual(screen.receive(link, TOKEN, watchdog=True), pixels)
            self.assertEqual([r.split()[1] for r in link.requests], [b'WD', b'SHOT1', b'WD'])
            clock.return_value = 1
            link = Slow(ack + record(0, pixels[:30]) + record(30, pixels[30:]), block=1)
            with self.assertRaises(TimeoutError):
                screen.receive(link, TOKEN, watchdog=True)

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
