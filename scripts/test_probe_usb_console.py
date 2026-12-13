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

    def test_early_handoff_does_not_satisfy_bootstrap(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        g = capture.__globals__
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446')
        marker = g['EARLY_MARKER']
        with patch.dict(g, usb_ports=lambda: [port]), patch.object(g['serial'], 'Serial') as opened:
            opened.return_value.in_waiting = 128
            for early, text, expected in [(True, marker, 0), (False, marker, 1), (True, marker[:-1], 1),
                                          (True, marker + b'\r\nNX769J EARLY early exception ESR=0x1\r\n', 1)]:
                with self.subTest(early=early, text=text), tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / 'capture'
                    opened.return_value.read.side_effect = [*(bytes([b]) for b in text), OSError('end')]
                    self.assertEqual(capture(g['CDC'], None, path, 2, build='24A446', early=early), expected)
                    self.assertEqual(path.read_bytes(), text)
            for options in [dict(early=True), dict(early=True, build='20F66'), dict(verify_return=True),
                            dict(early=True, build='24A446', require_xnu_marker=True)]:
                with self.assertRaises(ValueError):
                    capture(g['CDC'], None, Path('unused'), 1, **options)

    def test_early_failure_prefers_panic_text_even_on_lost_link(self):
        g = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture'].__globals__
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446',
                               location='1-2.2')
        panic = 'panic(cpu 0 caller 0xfffffff007c20478): image4 interface not available @kern_trustcache.c:592'
        pairs = ''.join(c * 2 for c in panic).encode() + b'\n\n'
        for stage, text, expected in [('panic', pairs, panic), ('panic', b'', 'panic'),
                                      ('early exception ESR=0x1', b'', 'early exception ESR=0x1')]:
            messages = []
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(g, usb_ports=lambda: [port], report=messages.append), \
                    patch.object(g['serial'], 'Serial') as opened:
                data = g['EARLY_MARKER'] + b'\r\nNX769J EARLY ' + stage.encode() + b'\r\n' + text
                opened.return_value.write.side_effect = len
                opened.return_value.in_waiting = 17
                opened.return_value.read.side_effect = [*(data[i:i+17] for i in range(0, len(data), 17)),
                                                        OSError('end')]
                path = Path(tmp) / 'capture'
                self.assertEqual(g['capture'](g['CDC'], None, path, 2, build='24A446', early=True,
                                              watchdog=True, verify_return=True), 1)
                self.assertIn('Boot failed: ' + expected, messages)
                self.assertIn('Watchdog return was not verified.', messages)
                self.assertEqual(path.read_bytes(), data)

    def test_cpu1_frames_may_split_the_irq_marker_and_panic(self):
        g = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture'].__globals__
        marker = g['XNU_MARKERS']['24A446']
        split = marker.index(b' irqs')
        panic = b'panic(cpu 0 caller 0xffff): fault'
        notice = b'\r\nNX769J EARLY panic\r\n'
        ack = b'\r\nNX769J WD ACK abcdef01\r\n'
        data = marker[:split] + notice + marker[split:] + b'\r\n' + panic[:4] + ack + panic[4:] + b'\n'
        for chunk in (1, 2, 7, 64, len(data)):
            stream = g['ObserverText']()
            text = b''.join(stream.console(data[i:i+chunk]) for i in range(0, len(data), chunk))
            self.assertEqual(text, marker + b'\r\n' + panic + b'\n')
        stream = g['ObserverText']()
        self.assertEqual(stream.console(b'\r\nNX769J WD ACK invalid\r\nmore'), b'\r\nNX769J WD ACK invalid\r\nmore')
        self.assertTrue(stream.console(b'\r\nNX769J EARLY ' + b'A' * 5000).endswith(b'A' * 5000))

        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446')
        messages = []
        with tempfile.TemporaryDirectory() as tmp, patch.dict(g, usb_ports=lambda: [port], report=messages.append), \
                patch.object(g['serial'], 'Serial') as opened:
            raw = g['BOOT_LEASE'] + data
            opened.return_value.in_waiting = 7
            opened.return_value.read.side_effect = [*(raw[i:i+7] for i in range(0, len(raw), 7)), OSError('end')]
            path = Path(tmp) / 'capture'
            self.assertEqual(g['capture'](g['CDC'], None, path, 2, build='24A446', early=True), 1)
            self.assertIn('Received ' + marker.decode(), messages)
            self.assertIn('Boot failed: ' + panic.decode(), messages)
            self.assertEqual(path.read_bytes(), raw)

    def test_unfed_boot_lease_never_writes_to_cdc(self):
        g = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture'].__globals__
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446',
                               location='1-2.2:1.0')
        edl = SimpleNamespace(vid=0x05c6, pid=0x9008, device='COM10', location='1-2.2')
        for elapsed, marker, expected in [(45.1, g['BOOT_LEASE'], 0), (15.1, g['BOOT_LEASE'], 1),
                                          (45.1, g['EARLY_MARKER'], 1)]:
            now = [10.0]
            packets = [marker[:12], marker[12:]]

            def read(_size):
                if packets:
                    return packets.pop(0)
                now[0] += elapsed
                raise OSError('reset')

            with self.subTest(elapsed=elapsed, marker=marker), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(g, usb_ports=lambda: [port] if packets else [edl]), \
                    patch.object(g['serial'], 'Serial') as opened, \
                    patch('time.monotonic', side_effect=lambda: now[0]):
                opened.return_value.in_waiting = 128
                opened.return_value.read.side_effect = read
                path = Path(tmp) / 'capture'
                self.assertEqual(g['capture'](g['CDC'], None, path, 80, build='24A446', early=True,
                                              verify_unfed=True, location='1-2.2'), expected)
                opened.return_value.write.assert_not_called()
                self.assertEqual(path.read_bytes(), marker)
                with self.assertRaises(ValueError):
                    g['capture'](g['CDC'], None, path, 80, watchdog=True, build='24A446', early=True,
                                 verify_unfed=True)

    def test_watchdog_must_return_at_same_usb_location_after_last_ack(self):
        capture = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['capture']
        g = capture.__globals__
        port = SimpleNamespace(vid=0x1209, pid=0x316d, device='COM20', serial_number='NX769J-24A446',
                               location='1-2.2:1.0')
        for path, elapsed, result in [('1-2.2', 15.3, 0), ('1-2.1', 15.3, 1), ('1-2.2', 2, 1)]:
            edl = SimpleNamespace(vid=0x05c6, pid=0x9008, device='COM10', location=path)
            now = [10.0]
            packets = []

            def write(data):
                packets.append(data)
                return len(data)

            def read(_size):
                if len(packets) == 4 and now[0] == 22:
                    now[0] += elapsed
                    raise OSError('ClearCommError')
                now[0] += 3
                return g['EARLY_MARKER'] + b'\r\nNX769J WD ACK ' + packets[-1][-9:-1] + b'\r\n'

            with self.subTest(path=path, elapsed=elapsed), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(g, usb_ports=lambda: [edl] if packets else [port]), \
                    patch.object(g['serial'], 'Serial') as opened, \
                    patch('time.monotonic', side_effect=lambda: now[0]), \
                    patch('time.sleep', side_effect=lambda delay: now.__setitem__(0, now[0] + delay)):
                opened.return_value.in_waiting = 128
                opened.return_value.write.side_effect = write
                opened.return_value.read.side_effect = read
                self.assertEqual(capture(g['CDC'], None, Path(tmp) / 'log', 80, watchdog=True,
                                         build='24A446', early=True, verify_return=True, location='1-2.2'), result)
                self.assertEqual(len(packets), 4)
                self.assertTrue(all(packet.startswith(b'NX769J WD FEED ') for packet in packets))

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
