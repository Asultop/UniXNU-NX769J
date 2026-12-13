import importlib.util
import runpy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from nx769j_cdc_panic import PanicDetector
from nx769j_cdc_watchdog import HostWatchdog


class PanicTest(unittest.TestCase):
    def test_split_headers_and_bounded_context(self):
        native = 'panic(cpu 7 caller 0xffff): "AMFI: No PMGR?"'
        doubled = ''.join(c * 2 for c in native)
        for line in (native, doubled, doubled.replace('00xx', '00xxother cpu\r\n'),
                     'NX769J panic: cdc=921\r\nAMFI: No PMGR?'):
            detector = PanicDetector()
            self.assertFalse(detector.observe(b'panic log ' * 10000))
            self.assertEqual(sum(detector.observe(bytes([c])) for c in line.encode()), 1)
            self.assertFalse(detector.observe(b'x' * 100000))
            self.assertLessEqual(len(detector.context), 1024)
            self.assertIn('No PMGR?', detector.reason())

    def test_only_decode_complete_pairs(self):
        line = 'panic(cpu 0 caller 0xffff): address 0x11223344'
        detector = PanicDetector()
        detector.observe(''.join(c * 2 for c in line).encode() + b'\r\n')
        self.assertEqual(detector.reason(), line)


class HeartbeatTest(unittest.TestCase):
    def test_one_outstanding_fragmented_ack_and_timeout(self):
        sent = []
        def write(data):
            sent.append(data)
            return len(data)
        wd = HostWatchdog(SimpleNamespace(write=write), lambda _: None)
        with patch('nx769j_cdc_watchdog.time.monotonic', return_value=10) as clock:
            wd.tick()
            self.assertRegex(sent[0], rb'^NX769J WD FEED [a-f0-9]{8}\n$')
            clock.return_value = 13
            wd.tick()
            self.assertEqual(len(sent), 1)
            wd.observe(b'\r\nNX769J WD ACK stale000\r\n')
            self.assertIsNone(wd.last_ack)
            for byte in wd.pending:
                wd.observe(bytes([byte]))
            self.assertEqual((wd.last_ack, wd.count), (13, 1))
            wd.tick()
            clock.return_value = 19
            with self.assertRaises(TimeoutError):
                wd.observe(wd.pending)
            self.assertEqual(len(sent), 2)

    def test_short_write(self):
        with self.assertRaises(OSError):
            HostWatchdog(SimpleNamespace(write=lambda _: 0)).tick()


@unittest.skipUnless(importlib.util.find_spec('serial'), 'pyserial is required for CDC capture')
class MarkerCaptureTest(unittest.TestCase):
    def test_phone_profile_needs_matching_serial_and_split_marker(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        serial = capture.__globals__['serial']
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM12', serial_number='NX769J-24A446')
        with patch.dict(capture.__globals__, usb_ports=lambda: [port]), patch.object(serial, 'Serial') as opened:
            opened.return_value.in_waiting = 128
            for build, expected in [('24A446', 0), ('20F66', 1)]:
                with self.subTest(build=build), tempfile.TemporaryDirectory() as tmp:
                    marker = f'NX769J XNU {build} kernel_bootstrap_thread irqs on'.encode('ascii')
                    opened.return_value.read.side_effect = [marker[:13], marker[13:], serial.SerialException('end')]
                    self.assertEqual(capture((port.vid, port.pid), None, Path(tmp) / 'log', 1, build='24A446'), expected)
            port.serial_number = 'NX769J-20F66'
            opened.reset_mock()
            with tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(capture((port.vid, port.pid), None, Path(tmp) / 'log', .01, build='24A446'), 1)
                opened.assert_not_called()

    def test_never_feed_edl_or_unknown_serial(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        port = SimpleNamespace(device='COM1', vid=0x1209, pid=0x316d, serial_number='other')
        with tempfile.TemporaryDirectory() as tmp, patch.dict(capture.__globals__, usb_ports=lambda: [port]), \
                patch.object(capture.__globals__['serial'], 'Serial') as opened:
            path = Path(tmp) / 'capture.bin'
            for identity in [(0x05c6, 0x9008), (1, 2)]:
                with self.assertRaises(ValueError):
                    capture(identity, 'COM1', path, 1, watchdog=True)
            self.assertEqual(capture((port.vid, port.pid), None, path, 0.02, watchdog=True), 1)
            opened.assert_not_called()
            self.assertFalse(path.exists())

    def test_disconnect_fails_even_with_marker_and_ack(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        serial = capture.__globals__['serial']
        port = SimpleNamespace(device='COM3', vid=0x1209, pid=0x316d, serial_number='NX769J-20F66')
        with tempfile.TemporaryDirectory() as tmp, patch.dict(capture.__globals__, usb_ports=lambda: [port]), \
                patch.object(serial, 'Serial') as opened, patch('secrets.token_hex', return_value='abc12345'):
            path = Path(tmp) / 'capture.bin'
            data = capture.__globals__['XNU_MARKER'] + b'\r\nNX769J WD ACK abc12345\r\n'
            opened.return_value.write.side_effect = len
            opened.return_value.in_waiting = 100
            opened.return_value.read.side_effect = [data, serial.SerialException('disconnected')]
            self.assertEqual(capture((port.vid, port.pid), None, path, 1, True, True), 1)
            self.assertEqual(path.read_bytes(), data)
            opened.return_value.write.assert_called_once_with(b'NX769J WD FEED abc12345\n')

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
                 ([marker, b'panic(c', b'pu 7 caller ', b'more data'], 1),
                 ([marker, b'ppaan', b'niicc((ccppuu  77', b'after panic'], 1),
                 ([b'NX769J pani', b'c: test', marker], 1),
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
