"""Exercise the CDC collector with a simulated port and atomic MINI publications."""
import ctypes
from contextlib import ExitStack
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_cdc_capture as capture
from test_nx769j_loader_timing import WITH_ENTRY


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.console = SimpleNamespace(vid=0x1209, pid=0x316e, location='1-2.2:x.0',
                                       device='COM31', serial_number='NX769J24A446')
        self.data = SimpleNamespace(**dict(vars(self.console), location='1-2.2:x.2', device='COM30'))
        self.ports = [self.data, self.console]
        self.signature = capture.boot_signature(WITH_ENTRY)
        self.pending = [b'previous tail\r\n' + self.signature, b'more']
        self.link = SimpleNamespace(is_open=False, timeout=.25, in_waiting=1024,
                                    read=lambda n: self.pending.pop(0))
        self.link.open = lambda: setattr(self.link, 'is_open', True)
        self.link.close = lambda: setattr(self.link, 'is_open', False)
        self.enters = 0

    def open_serial(self, **kw):
        self.enters += 1
        return self.link

    def reopen(self, source=WITH_ENTRY, errno=995, ports=None):
        return capture.resume_after_abort(source, dict(read_errno=errno), self.console,
            ports=ports or (lambda: self.ports), serial_factory=self.open_serial)

    def test_exact_replay_preserves_queued_prefix_without_input(self):
        queued = b'x' * 15266 + b'\r\n'
        for split in (1, 14, 29, len(self.signature)-1):
            self.pending = [queued + self.signature[:split], self.signature[split:], b'data']
            with self.reopen() as link:
                self.assertEqual(link.read(), queued + self.signature)
                self.assertEqual(link.read(), b'data')
                self.assertFalse(hasattr(link, 'write'))
                record = link.finish()
                self.assertEqual(record['observer_offset'], 15268)
                self.assertFalse(record['continuous'])
                self.assertTrue(record['resumed'])
            self.assertFalse(self.link.is_open)

    def test_reject_unknown_abort_or_boot(self):
        for errno, source in [(5, WITH_ENTRY), (995, b'bad'), (995, WITH_ENTRY + WITH_ENTRY)]:
            with self.assertRaises(ValueError), self.reopen(source, errno):
                self.fail()
        self.assertEqual(self.enters, 0)
        for raw in (self.signature.replace(b'192000000', b'192000001'),
                    self.signature + self.signature, b'other' + self.signature,
                    b'NX769J WD RESET\n' + self.signature, b'panic(cpu\n' + self.signature):
            self.pending = [raw]
            with self.assertRaises((ValueError, RuntimeError)), self.reopen():
                self.fail()
            self.assertFalse(self.link.is_open)

    def test_reject_changed_pair_or_edl(self):
        self.data.location = '1-4:x.2'
        with self.assertRaises(RuntimeError), self.reopen():
            self.fail()
        self.data.location = '1-2.2:x.2'
        self.ports.append(SimpleNamespace(vid=0x05c6, pid=0x9008))
        with self.assertRaises(RuntimeError), self.reopen():
            self.fail()
        self.assertEqual(self.enters, 0)
        samples = iter([self.ports[:2], self.ports[:2], self.ports])
        with self.assertRaises(RuntimeError), self.reopen(ports=lambda: next(samples)):
            self.fail()
        self.assertFalse(self.link.is_open)

    def test_abort_during_reopened_read_and_later_generation(self):
        with self.reopen() as segment:
            segment.read()
            self.pending = [b'NX769J DAR', b'WINBOOT 24A446']
            self.assertEqual(segment.read(), b'NX769J DAR')
            with self.assertRaisesRegex(RuntimeError, 'Additional'):
                segment.read()
        self.pending = [b'q' * capture.READ_LIMIT] * 5
        with self.assertRaises(TimeoutError), self.reopen():
            self.fail()
        self.assertFalse(self.link.is_open)


class PreviewTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.index = Path(folder.name) / 'index.json'
        self.gate = capture.PreviewGate(self.index)

    def publish(self, **changes):
        row = dict(seq=8, sample_us=95000, file='08-95ms.png', bad_rows=0,
                   finished=False, age=1.5, incoming=None)
        row.update(changes)
        temp = self.index.with_suffix('.tmp')
        temp.write_text(json.dumps(row))
        temp.replace(self.index)
        return row

    def test_gate_precedes_image_work_even_for_rejected_scenes(self):
        self.publish()
        self.assertIsNone(self.gate.poll(1, after_seq=8, after_us=0))
        self.publish(seq=9)
        self.assertIsNone(self.gate.poll(2, after_seq=8, after_us=95000))
        fresh = self.publish(seq=10, sample_us=96000, file='10-96ms.png')
        self.assertEqual(self.gate.poll(3, after_seq=8, after_us=95000), fresh)
        # The image classifier declined seq 10. A newer incoming row changes
        # the index JSON while the published image stays the same.
        self.publish(**dict(fresh, age=3, incoming=dict(seq=11, rows=1)))
        self.assertIsNone(self.gate.poll(4, after_seq=8, after_us=95000))
        self.publish(seq=9, sample_us=96000)
        self.assertIsNone(self.gate.poll(5, after_seq=8, after_us=95000))

    def test_no_io_when_done_or_throttled_no_reread_when_unchanged(self):
        self.publish()
        self.assertIsNotNone(self.gate.poll(0))
        with patch.object(Path, 'stat', side_effect=AssertionError('unexpected stat')):
            self.assertIsNone(self.gate.poll(.05))
            self.assertIsNone(self.gate.poll(10, done=True))
        with patch.object(Path, 'read_bytes', side_effect=AssertionError('unexpected read')):
            self.assertIsNone(self.gate.poll(11))

    def test_missing_invalid_or_stale_never_triggers_comparison(self):
        self.assertIsNone(self.gate.poll(0))
        self.index.write_text('{')
        self.assertIsNone(self.gate.poll(1))
        for n, bad in enumerate((dict(bad_rows=1), dict(age=None), dict(age=22.01),
                                 dict(age=-1), dict(age=float('nan')), dict(seq=True),
                                 dict(sample_us='9'), dict(file=''), dict(finished=True)), 2):
            self.publish(**bad)
            self.assertIsNone(self.gate.poll(n), bad)
        self.publish(age=22)
        self.assertIsNotNone(self.gate.poll(15))


class ReaderTests(unittest.TestCase):
    def test_public_fallback_has_no_error_or_queue_capacity_evidence(self):
        sizes = []

        def read(size):
            sizes.append(size)
            return b'\x00a\r\n\xff' if size > 1 else b''

        link = SimpleNamespace(is_open=True, timeout=.25, in_waiting=70000, read=read)
        with capture.CaptureReader(link) as reader:
            self.assertEqual(reader.read(), b'\x00a\r\n\xff')
            link.in_waiting = 0
            self.assertEqual(reader.read(), b'')
        self.assertEqual(sizes, [32768, 1])
        self.assertTrue(link.is_open)
        record = json.loads(json.dumps(reader.finish()))
        self.assertEqual(record['backend'], 'pyserial')
        self.assertEqual(record['bytes_read'], 5)
        self.assertEqual(record['max_waiting'], 70000)
        self.assertIsNone(record['reported_rx_bytes'])
        self.assertIsNone(record['ce_rxover'])
        self.assertIsNone(record['ce_overrun'])
        self.assertEqual(record['loss'], 'unknown')
        with self.assertRaises(RuntimeError):
            reader.read()

    def test_finite_read_timeout_required(self):
        with self.assertRaises(ValueError):
            capture.CaptureReader(SimpleNamespace(is_open=True, timeout=None))

    @unittest.skipUnless(sys.platform == 'win32', 'requires Windows overlapped file I/O')
    def test_real_overlapped_api_on_temporary_file(self):
        try:
            from serial import win32
        except ImportError:
            self.skipTest('requires pySerial')
        self.assertEqual((ctypes.sizeof(capture._CommProp),
                          capture._CommProp.dwCurrentRxQueue.offset), (64, 48))
        with TemporaryDirectory() as folder, ExitStack() as stack:
            path = Path(folder) / 'test.bin'
            data = bytes(range(256)) * 128
            path.write_bytes(data)
            handle = win32.CreateFile(str(path), win32.GENERIC_READ, 0, None, win32.OPEN_EXISTING,
                                      win32.FILE_ATTRIBUTE_NORMAL | win32.FILE_FLAG_OVERLAPPED, None)
            self.assertNotIn(handle, (None, win32.INVALID_HANDLE_VALUE))
            stack.callback(win32.CloseHandle, handle)
            ov = win32.OVERLAPPED()
            ov.hEvent = win32.CreateEvent(None, 1, 0, None)
            self.assertTrue(ov.hEvent)
            stack.callback(win32.CloseHandle, ov.hEvent)
            link = SimpleNamespace(is_open=True, timeout=.25, dtr=False,
                                   _port_handle=handle, _overlapped_read=ov)
            self.assertIs(capture._win32_api(link), win32)
            api = SimpleNamespace(**vars(win32))
            samples = iter((0, len(data), 0))

            def sample(h, flags, status):
                self.assertEqual(h, handle)
                status._obj.cbInQue = next(samples)
                return True

            api.ClearCommError = sample
            api.SetupComm = lambda *args: True
            with patch.object(capture, '_win32_api', return_value=api), capture.CaptureReader(link) as reader:
                self.assertEqual(reader.read(), data)
            self.assertIsNone(reader.finish()['reported_rx_bytes'])


class Overlapped(ctypes.Structure):
    _fields_ = [('hEvent', ctypes.c_void_p)]


class SimulatedWindows:
    """Serve a single synthetic stream. Every ClearCommError consumes one sample."""

    DWORD = ctypes.c_uint32
    ERROR_IO_PENDING = 997

    class COMSTAT(ctypes.Structure):
        _fields_ = [('cbInQue', ctypes.c_uint32), ('cbOutQue', ctypes.c_uint32)]

    def __init__(self, samples):
        self.samples = iter(samples)
        self.requests = []
        self.sizes = []
        self.setup_ok = self.result_ok = True
        self.error = self.ERROR_IO_PENDING

    def GetLastError(self):
        return self.error

    def SetupComm(self, handle, rx, tx):
        self.requests.append((handle, rx, tx))
        return self.setup_ok

    def ClearCommError(self, handle, flags, stat):
        assert handle == 44
        sample = next(self.samples)
        if sample is None:
            return False
        flags._obj.value, stat._obj.cbInQue = sample
        return True

    def ResetEvent(self, event):
        return event == 55

    def ReadFile(self, handle, buf, n, count, ov):
        assert handle == 44 and ov._obj.hEvent == 55
        self.sizes.append(n)
        self.data = b'a\x00\xff\n'[:n]
        ctypes.memmove(buf, self.data, len(self.data))
        return False

    def GetOverlappedResult(self, handle, ov, count, wait):
        assert wait and handle == 44 and ov._obj.hEvent == 55
        count._obj.value = len(self.data)
        return self.result_ok


class WindowsTests(unittest.TestCase):
    def open_reader(self, samples, *, dtr=False, reported=65536, setup_ok=True):
        self.api = SimulatedWindows(samples)
        self.api.setup_ok = setup_ok
        self.enterContext(patch.object(capture, '_win32_api', return_value=self.api))
        self.enterContext(patch.object(capture, '_reported_rx', return_value=reported))
        # Any access to pySerial's in_waiting or read would erase the flags.
        link = SimpleNamespace(is_open=True, timeout=.25, _port_handle=44,
                               _overlapped_read=Overlapped(55), dtr=dtr)
        return capture.CaptureReader(link)

    def test_one_read_per_sample_and_final_flags(self):
        reader = self.open_reader([(0, 0), (0, 80000), (1, 0), (2, 9)])
        self.assertEqual(self.api.requests, [(44, 1 << 20, 4096)])
        with reader:
            self.assertEqual(reader.read(), b'a\x00\xff\n')
            self.assertFalse(reader.rx_fault)
            self.assertEqual(reader.read(), b'a')
            self.assertTrue(reader.rx_fault)
        record = json.loads(json.dumps(reader.finish()))
        self.assertEqual(self.api.sizes, [32768, 1])
        self.assertEqual(record['bytes_read'], 5)
        self.assertEqual(record['max_waiting'], 80000)
        self.assertEqual(record['end_waiting'], 9)
        self.assertEqual(record['setup'], 'accepted')
        self.assertEqual(record['reported_rx_bytes'], 65536)
        self.assertEqual(record['loss'], 'driver_reported_overrun')
        self.assertIsNone(record['lost_bytes'])
        self.assertEqual((record['ce_rxover'], record['ce_overrun']), (1, 1))
        self.assertEqual([(e['offset'], e['flags']) for e in record['events']], [(4, 1), (5, 2)])

    def test_quiet_flags_and_ignored_setup_do_not_prove_lossless_capture(self):
        reader = self.open_reader([(0, 0), (0, 1), (0, 0)], reported=0, setup_ok=False)
        self.assertEqual(reader.read(), b'a')
        record = reader.finish()
        self.assertEqual(record['setup'], 'failed')
        self.assertIsNone(record['reported_rx_bytes'])
        self.assertEqual(record['ce_rxover'], 0)
        self.assertEqual(record['loss'], 'unknown')

    def test_flag_sample_log_bounded_and_counters_cover_all_observations(self):
        reader = self.open_reader([(0, 0)] + [(3, 4)] * 45 + [(0, 0)])
        for _ in range(45):
            reader.read()
        record = reader.finish()
        self.assertEqual(record['ce_samples'], 47)
        self.assertEqual(record['flag_samples'], 45)
        self.assertEqual((record['ce_rxover'], record['ce_overrun']), (45, 45))
        self.assertEqual(len(record['events']), 32)
        self.assertIsNone(record['lost_bytes'])

    def test_skip_setup_on_active_link_and_preserve_non_overrun_flags(self):
        for dtr, queued in ((True, 0), (False, 6)):
            reader = self.open_reader([(8, queued), (0, 0)], dtr=dtr)
            self.assertFalse(self.api.requests)
            self.assertTrue(reader.rx_fault)
            self.assertEqual(reader.finish()['loss'], 'unknown')

    def test_failed_pending_read_never_replays_or_masks_original_error(self):
        reader = self.open_reader([(0, 0), (0, 1), None])
        self.api.result_ok = False
        with self.assertRaisesRegex(OSError, 'GetOverlappedResult'), reader:
            reader.read()
        self.assertEqual(self.api.sizes, [1])
        self.assertIn('ClearCommError', reader.finish()['final_error'])
        self.assertTrue(reader.rx_fault)


if __name__ == '__main__':
    unittest.main()
