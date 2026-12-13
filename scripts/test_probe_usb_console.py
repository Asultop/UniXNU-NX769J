import importlib.util
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from nx769j_cdc_boot import BOOT_LEASE, ObserverText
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


class BootProgressTest(unittest.TestCase):
    def test_fileset_progress_separates_module_wait_and_root_selection(self):
        uuid = b'E3F4AED0-4454-4D5B-833C-E27E99C4F67B'
        media = (b'Waiting on <dict ID="0"><key>IOProviderClass</key><string ID="1">IOMedia</string>'
                 b'<key>IOPropertyMatch</key><dict ID="2"><key>UUID</key><string ID="3">' + uuid +
                 b'</string></dict></dict>\r\n')
        raw = (b'apfs_module_start:3381: load: com.apple.filesystems.apfs, v3288.2.1\n' +
               media.replace(b'IOProviderClass', b'IONameMatch') +
               media.replace(b'IOMedia', b'IOService') + media.replace(uuid, b'invalid') +
               media.replace(b'4454', b'44\r\nNX769J WD ACK 0123abc4\r\n54') + media)
        for size in (1, 17, 512, len(raw)):
            messages = []
            with self.subTest(size=size):
                stream = ObserverText(messages.append)
                for i in range(0, len(raw), size):
                    stream.console(raw[i:i+size])
                self.assertEqual(messages, ['XNU: APFS module loaded', 'XNU: waiting for IOMedia UUID ' + uuid.decode()])
                stream.console(b'BSD root: disk3s1, major 1, minor 2\nBSD root: disk3s1\n')
                self.assertEqual(messages[2:], ['XNU: BSD root disk3s1'])
                stream.console(b'X' * 20000)
                self.assertLessEqual(len(stream.progress.tail), 1024)

    def test_root_panic_retains_uuid_with_interleaved_doubled_text(self):
        verdicts = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['verdicts']
        uuid = 'E3F4AED0-4454-4D5B-833C-E27E99C4F67B'
        wait = ('Waiting on <dict ID="0"><key>IOProviderClass</key><string ID="1">IOMedia</string>'
                '<key>IOPropertyMatch</key><dict ID="2"><key>UUID</key><string ID="3">' + uuid +
                '</string></dict></dict>\nStill waiting for root device\n')
        panic = 'panic(cpu 0 caller 0x1): Failed to mount root device @IOKitBSDInit.cpp:1001'
        doubled = ''.join(c * 2 for c in panic)
        for cut in (1, 15, 66, len(doubled) - 1):
            raw = BOOT_LEASE.decode() + wait + doubled[:cut] + '\r\nNX769J EARLY panic\r\n' + doubled[cut:] + '\n'
            first, stages = verdicts(raw)[:2]
            self.assertEqual(first[1], 'FAIL')
            self.assertIn(panic, first[2])
            self.assertIn('waiting for IOMedia UUID ' + uuid + ' -> still waiting for root device', stages[2])

    def test_security_milestones_require_success_and_survive_split_ack(self):
        lines = (b'FIPSPOST_KEXT fipspost_post:174: PASSED: one test\n'
                 b'corecrypto_kext_start completed successfully\n'
                 b'attempting to load 2 external trust cache modules\n')
        messages = []
        stream = ObserverText(messages.append)
        stream.console(lines)
        self.assertEqual(messages, [])
        data = (b'FIPSPOST_KEXT fipspost_post:229: all tests PASSED (57 ms)\n'
                b'Security policy loaded: AppleImage4 hooks\n'
                b'Security policy loaded: Apple Mobile File Inte\r\nNX769J WD ACK deadbeef\r\ngrity (AMFI)\n'
                b'completed loading external trust cache modules\n')
        for byte in data * 2:
            stream.console(bytes([byte]))
        self.assertEqual(messages, ['XNU: corecrypto POST passed', 'XNU: AppleImage4 policy loaded',
                                    'XNU: AMFI policy loaded', 'XNU: external trust caches loaded'])
        stream.console(b'BSD root: di\r\nNX769J EARLY dropped=0x0000000000000100\r\nsk3s1\n')
        self.assertEqual(stream.progress.last, 'external trust caches loaded')

    def test_offline_first_light_preserves_faults_and_root_wait(self):
        verdicts = runpy.run_path(str(Path(__file__).with_name('nx769j-milestone.py')))['verdicts']

        def first(raw):
            return verdicts((BOOT_LEASE + raw).decode())[0][1:]

        log = (b'NX769J EARLY start_first_cpu\r\nDarwin Kernel Version 25.5.0\n'
               b'/System/Library/Extensions\nStill waiting for ro\r\nNX769J WD ACK 01aa45ff\r\not device\n')
        self.assertEqual(first(log), ('PARTIAL', 'still waiting for root device, no user space confirmed'))
        self.assertEqual(first(log + b'BSD root: disk3s1\n'),
                         ('PARTIAL', 'BSD root disk3s1, no user space confirmed'))
        self.assertEqual(first(log + b'\r\nNX769J EARLY early exception ESR=1\r\n'),
                         ('FAIL', 'early exception ESR=1'))
        state, error = first(log + b'panic(c\r\nNX769J EARLY panic\r\npu 0 caller 0x1): fault\n')
        self.assertEqual(state, 'FAIL')
        self.assertIn('panic(cpu 0 caller 0x1): fault', error)


@unittest.skipUnless(importlib.util.find_spec('serial'), 'pyserial is required for CDC capture')
class MarkerCaptureTest(unittest.TestCase):
    def test_watchdog_time_includes_enumeration_and_root_timeout(self):
        main = runpy.run_path(str(Path(__file__).with_name('probe-usb-console.py')))['main']
        for build, options, seconds in [('24A446', ['--watchdog'], 120), ('24A446', [], 90),
                                        ('20F66', ['--watchdog'], 90),
                                        ('24A446', ['--watchdog', '--seconds', '30'], 30)]:
            argv = ['probe', '--usb-id', '1209:316d', '--build', build, '--out', 'unused', *options]
            capture = Mock(return_value=0)
            with self.subTest(argv=argv), patch.object(sys, 'argv', argv), patch.dict(main.__globals__, capture=capture):
                self.assertEqual(main(), 0)
                self.assertEqual(capture.call_args.args[3], seconds)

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
                            dict(watchdog=True, watchdog_acks=20),
                            dict(watchdog=True, verify_return=True, watchdog_acks=0),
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
        for path, elapsed, acks, result in [('1-2.2', 15.3, None, 0), ('1-2.1', 15.3, None, 1),
                                            ('1-2.2', 2, None, 1), ('1-2.2', 15.5, 20, 0)]:
            goal = acks or 4
            edl = SimpleNamespace(vid=0x05c6, pid=0x9008, device='COM10', location=path)
            now = [10.0]
            packets = []

            def write(data):
                packets.append(data)
                return len(data)

            def read(_size):
                if len(packets) == goal and now[0] == 10 + 3 * goal:
                    now[0] += elapsed
                    raise OSError('ClearCommError')
                now[0] += 3
                return g['EARLY_MARKER'] + b'\r\nNX769J WD ACK ' + packets[-1][-9:-1] + b'\r\n'

            with self.subTest(path=path, elapsed=elapsed, acks=acks), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(g, usb_ports=lambda: [edl] if packets else [port]), \
                    patch.object(g['serial'], 'Serial') as opened, \
                    patch('time.monotonic', side_effect=lambda: now[0]), \
                    patch('time.sleep', side_effect=lambda delay: now.__setitem__(0, now[0] + delay)):
                opened.return_value.in_waiting = 128
                opened.return_value.write.side_effect = write
                opened.return_value.read.side_effect = read
                self.assertEqual(capture(g['CDC'], None, Path(tmp) / 'log', 80, watchdog=True,
                                         build='24A446', early=True, verify_return=True,
                                         watchdog_acks=acks, location='1-2.2'), result)
                self.assertEqual(len(packets), goal)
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
