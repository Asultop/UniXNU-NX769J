import importlib.util
import runpy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec('serial'), 'pyserial is required for CDC capture')
class MarkerCaptureTest(unittest.TestCase):
    def test_windows_open_purge_precedes_first_transmit(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        serial = capture.__globals__['serial']
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM12')
        marker = capture.__globals__['XNU_MARKER']

        class WinPort:
            def __init__(self, port=None, **kwargs):
                self.port = port
                self.buffer = bytearray()
                self.is_open = False
                self._dtr = True
                if port is not None:
                    self.open()

            def open(self):
                self.is_open = True
                self.dtr = self._dtr
                self.buffer.clear()  # serialwin32 purges RX after applying its DCB

            @property
            def dtr(self):
                return self._dtr

            @dtr.setter
            def dtr(self, value):
                self._dtr = value
                if value and self.is_open:
                    self.buffer.extend(marker)

            @property
            def in_waiting(self):
                return len(self.buffer)

            def read(self, size):
                if not self.buffer:
                    raise serial.SerialException('disconnected')
                data = bytes(self.buffer[:size])
                del self.buffer[:size]
                return data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.is_open = False

        with patch.dict(capture.__globals__, usb_ports=lambda: [port]), patch.object(serial, 'Serial', WinPort):
            with tempfile.TemporaryDirectory() as tmp:
                destination = Path(tmp) / 'capture.bin'
                self.assertEqual(capture((port.vid, port.pid), None, destination, 2, True), 0)
                self.assertEqual(destination.read_bytes(), marker)

    def test_only_the_full_marker_qualifies_a_capture(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        serial = capture.__globals__['serial']
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM12')
        marker = b'NX769J XNU 20F66 kernel_bootstrap_thread irqs on'
        cases = [([b'noise\x00', marker[:8], marker[8:18], marker[18:], b'\r\npanic'], 0),
                 ([marker[:-1]], 1), ([b'other device output'], 1), ([], 1)]
        with patch.dict(capture.__globals__, usb_ports=lambda: [port]), patch.object(serial, 'Serial') as opened:
            opened.return_value.in_waiting = 1024
            for chunks, expected in cases:
                with self.subTest(chunks=chunks), tempfile.TemporaryDirectory() as tmp:
                    destination = Path(tmp) / 'capture.bin'
                    opened.return_value.read.side_effect = [*chunks, serial.SerialException('disconnected')]
                    self.assertEqual(capture((port.vid, port.pid), None, destination, 2, True), expected)
                    self.assertEqual(destination.read_bytes(), b''.join(chunks))


if __name__ == '__main__':
    unittest.main()
