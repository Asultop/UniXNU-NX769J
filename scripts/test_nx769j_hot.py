"""Host and descriptor regression tests for the two NX769J USB roles."""
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

if __package__:
    from . import nx769j_hot as hot
    from .nx769j_console_port import console_build
else:
    import nx769j_hot as hot
    from nx769j_console_port import console_build


class Link:
    def __init__(self):
        self.reply = b''
        self.command = (0, 0)

    def write(self, frame):
        magic, op, seq, n, crc = struct.unpack('<4s4I', frame[:20])
        assert magic == b'HOT1' and n == len(frame) - 20 and zlib.crc32(frame[20:]) == crc
        data = struct.pack('<4I', 0x76900001, 1, *self.command)
        self.reply = struct.pack('<4s4I', b'HOTR', 0, seq, len(data), zlib.crc32(data)) + data
        if op == hot.SET:
            self.command = seq, struct.unpack('<I', frame[20:])[0]
        return len(frame)

    def read(self, n):
        n = min(n, 3)
        chunk, self.reply = self.reply[:n], self.reply[n:]
        return chunk


class DualTests(unittest.TestCase):
    def test_kernel_archive_retains_late_console_services(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / 'package/usb/Nx769jCdc.c').read_text(encoding='utf-8')
        builder = (root / 'scripts/build-nx769j-cdc.py').read_text(encoding='utf-8')
        self.assertEqual(source.count('#if !defined(NX769J_CDC_EARLY) || defined(NX769J_CDC_LATE_FEATURES)'), 10)
        self.assertIn('-DNX769J_CDC_LATE_FEATURES=1', builder)
        self.assertIn('-ffile-prefix-map={DEVICE}=/nx769j', builder)
        self.assertIn('NX769J SHOT1 ', source)
        self.assertNotIn('if (keyinject) key_byte', source)

    def test_windows_incomplete_location(self):
        import sys
        module = sys.modules[hot.paired_ports.__module__]
        def port(name, where):
            return SimpleNamespace(vid=0x1209, pid=0x316e, device=name, location=where,
                                   serial_number='NX769J24A446')
        console, data = port('COM33', None), port('COM35', '1-2.2:x.2')
        with patch.object(module.sys, 'platform', 'win32'), \
                patch.object(module, '_windows_parent', side_effect=['a', 'b', 'x', 'x']):
            with self.assertRaises(RuntimeError):
                hot.select([data, console], '1-2.2')
            self.assertEqual(hot.select([console, data], '1-2.2'), 'COM35')
            self.assertEqual(console.location, '1-2.2:x.0')

    def test_roles(self):
        def port(mi, name):
            return SimpleNamespace(vid=0x1209, pid=0x316e, location='1-2.2:x.' + mi,
                                   device=name, serial_number='NX769J24A446')
        console, data = port('0', 'COM32'), port('2', 'COM31')
        self.assertEqual(hot.select([data, console], '1-2.2'), data.device)
        self.assertEqual(console_build(console), '24A446')
        self.assertIsNone(console_build(data))
        for ports in ([console], [data], [data, console, data]):
            with self.assertRaises(RuntimeError):
                hot.select(ports, '1-2.2')
        console.serial_number = 'NX789J'
        self.assertIsNone(console_build(console))

    def test_updates(self):
        link = Link()
        self.assertTrue(hot.control(link, 'ping')['ready'])
        for name in ('touch', 'desktop', 'both', 'hold', 'base'):
            self.assertEqual(hot.control(link, name)['profile'], name)
            self.assertEqual(hot.control(link, 'status')['profile'], name)

    def test_corruption(self):
        class Bad(Link):
            def write(self, frame):
                n = super().write(frame)
                self.reply = self.reply[:-1] + b'X'
                return n
        with self.assertRaises(ValueError):
            hot.control(Bad(), 'ping')

    @unittest.skipUnless(shutil.which('cc'), 'host C compiler required')
    def test_transport(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'cdc'
            for flags in ([], ['-DNX769J_DUAL_CDC=1']):
                subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', *flags,
                                '-Ipackage/usb', 'package/usb/Dwc3.c', 'package/tests/Nx769jCdcEp0.c',
                                '-o', exe], cwd=root, check=True)
                subprocess.run([exe], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
