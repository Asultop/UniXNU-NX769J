"""Single-reader CDC capture helpers for a supervised handset run."""
import ctypes
from contextlib import contextmanager
import hashlib
import json
import math
from pathlib import Path
import sys
import time


CE_RXOVER, CE_OVERRUN = 1, 2
READ_LIMIT = 32768


def _win32_api(link):
    if sys.platform == 'win32' and getattr(link, '_port_handle', None):
        try:
            from serial import win32
            needed = ('DWORD', 'COMSTAT', 'ClearCommError', 'ResetEvent', 'ReadFile',
                      'GetLastError', 'ERROR_IO_PENDING', 'GetOverlappedResult')
            if (all(hasattr(win32, name) for name in needed) and
                    isinstance(getattr(link, '_overlapped_read', None), win32.OVERLAPPED) and
                    link._overlapped_read.hEvent):
                return win32
        except (ImportError, AttributeError):
            pass
    return None


class _CommProp(ctypes.Structure):
    """WinBase.h COMMPROP with the unused fields grouped by width."""
    _fields_ = [('wPacketLength', ctypes.c_uint16), ('wPacketVersion', ctypes.c_uint16),
                ('service_through_baud', ctypes.c_uint32 * 9),
                ('settable_data_and_stop', ctypes.c_uint16 * 2),
                ('dwCurrentTxQueue', ctypes.c_uint32), ('dwCurrentRxQueue', ctypes.c_uint32),
                ('provider_specific', ctypes.c_uint32 * 2), ('wcProvChar', ctypes.c_uint16)]


def _reported_rx(handle):
    # pySerial exposes SetupComm without GetCommProperties. SetupComm only hints at capacity.
    get = ctypes.WinDLL('kernel32', use_last_error=True).GetCommProperties
    get.argtypes = [ctypes.c_void_p, ctypes.POINTER(_CommProp)]
    get.restype = ctypes.c_int
    prop = _CommProp()
    if not get(handle, ctypes.byref(prop)):
        raise ctypes.WinError(ctypes.get_last_error())
    return prop.dwCurrentRxQueue


class CaptureReader:
    """Read the existing open link. The caller owns DTR, writes, raw storage and close.

    Enter before asserting DTR. Avoid other reads or queue queries on this link.
    pySerial for Windows clears error bits in both in_waiting and read().
    """

    def __init__(self, link, *, rx_bytes=1 << 20):
        if not link.is_open or link.timeout is None or not math.isfinite(link.timeout):
            raise ValueError('CDC capture needs an open port with a finite timeout')
        if type(rx_bytes) is not int or not 0 < rx_bytes <= 0xffffffff:
            raise ValueError('RX queue size must be a positive DWORD')
        self.link = link
        self._finished = self.rx_fault = False
        self._start = time.monotonic_ns()
        self._returned = None
        self._stats = dict(backend='pyserial', requested_rx_bytes=rx_bytes, setup='unsupported',
                           reported_rx_bytes=None, max_waiting=0, end_waiting=None,
                           bytes_read=0, max_service_gap_us=0, ce_samples=None, flag_samples=None,
                           ce_rxover=None, ce_overrun=None, events=[],
                           loss='unknown', lost_bytes=None)
        self._api = _win32_api(link)
        if self._api:
            self._handle = link._port_handle
            self._buffer = ctypes.create_string_buffer(READ_LIMIT)
            stats = self._stats
            stats.update(backend='win32', ce_rxover=0, ce_overrun=0, ce_samples=0, flag_samples=0)
            before = self._sample('open')
            if link.dtr or before.cbInQue or before.cbOutQue:
                stats['setup'] = 'skipped_active'
            elif hasattr(self._api, 'SetupComm'):
                if self._api.SetupComm(self._handle, rx_bytes, 4096):
                    stats['setup'] = 'accepted'
                else:
                    stats.update(setup='failed', setup_error=self._api.GetLastError())
            try:
                stats['reported_rx_bytes'] = _reported_rx(self._handle) or None
            except (OSError, AttributeError) as exc:
                stats['properties_error'] = str(exc)

    def _sample(self, phase):
        api, stats = self._api, self._stats
        flags, status = api.DWORD(), api.COMSTAT()
        if not api.ClearCommError(self._handle, ctypes.byref(flags), ctypes.byref(status)):
            self.rx_fault = True
            raise OSError(api.GetLastError(), 'ClearCommError failed')
        stats['ce_samples'] += 1
        stats['max_waiting'] = max(stats['max_waiting'], status.cbInQue)
        if flags.value:
            self.rx_fault = True
            stats['flag_samples'] += 1
            stats['ce_rxover'] += bool(flags.value & CE_RXOVER)
            stats['ce_overrun'] += bool(flags.value & CE_OVERRUN)
            if flags.value & (CE_RXOVER | CE_OVERRUN):
                stats['loss'] = 'driver_reported_overrun'
            # Offset identifies the observation. A sticky flag has no precise loss position.
            if len(stats['events']) < 32:
                stats['events'].append(dict(phase=phase, flags=flags.value, waiting=status.cbInQue,
                                            offset=stats['bytes_read'],
                                            elapsed_us=(time.monotonic_ns() - self._start) // 1000))
        return status

    def _read_windows(self):
        api, handle, ov = self._api, self._handle, self.link._overlapped_read
        waiting = self._sample('read').cbInQue
        if not waiting and self.link.timeout == 0:
            return b''
        if not api.ResetEvent(ov.hEvent):
            raise OSError(api.GetLastError(), 'ResetEvent failed')
        size = max(1, min(waiting, len(self._buffer)))
        count = api.DWORD()
        if not api.ReadFile(handle, self._buffer, size, ctypes.byref(count), ctypes.byref(ov)):
            code = api.GetLastError()
            if code != api.ERROR_IO_PENDING:
                raise OSError(code, 'ReadFile failed')
        # Reuse the existing event and COMMTIMEOUTS. Never retry through pySerial.
        if not api.GetOverlappedResult(handle, ctypes.byref(ov), ctypes.byref(count), True):
            raise OSError(api.GetLastError(), 'GetOverlappedResult failed')
        return self._buffer[:count.value]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.finish()

    def read(self):
        if self._finished:
            raise RuntimeError('CDC capture already finished')
        stats = self._stats
        if self._returned is not None:
            gap = (time.monotonic_ns() - self._returned) // 1000
            stats['max_service_gap_us'] = max(stats['max_service_gap_us'], gap)
        try:
            if self._api:
                data = self._read_windows()
            else:
                waiting = self.link.in_waiting
                stats['max_waiting'] = max(stats['max_waiting'], waiting)
                data = self.link.read(max(1, min(waiting, READ_LIMIT)))
        except OSError as exc:
            self.rx_fault = True
            stats['read_error'] = str(exc)
            stats['read_errno'] = getattr(exc, 'winerror', None) or exc.errno
            raise
        stats['bytes_read'] += len(data)
        self._returned = time.monotonic_ns()
        return data

    def finish(self):
        """Finalize before closing the port. The record never infers an intact byte stream."""
        if self._api and not self._finished:
            try:
                self._stats['end_waiting'] = self._sample('finish').cbInQue
            except OSError as exc:
                self._stats['final_error'] = str(exc)
        self._finished = True
        return self._stats


def boot_signature(first):
    """Validate the original 24A446 preamble, including entry and DXE ticks."""
    import nx769j_loader_timing as timing
    timing.decode(first, require_entry=True)
    begin = first.index(timing.START.encode())
    end = first.index(b'\n', first.index(timing.ENTRY, begin)) + 1
    return first[begin:end]


class _ResumedConsole:
    """Expose only reads. A reattachment is never an uninterrupted capture."""

    def __init__(self, reader, expected, deadline):
        self._reader = reader
        self._initial = b''
        self._signature = expected
        # The observer may have queued data before it replays its welcome.
        # Save these bytes too, but never interpret them as a new gesture.
        pending = bytearray()
        while len(pending) <= 4 * READ_LIMIT and time.monotonic() < deadline:
            chunk = reader.read()
            if reader.rx_fault:
                raise OSError('CDC receive fault during reattachment')
            if not chunk:
                continue
            pending.extend(chunk)
            if b'NX769J WD RESET' in pending or b'panic(cpu' in pending:
                raise RuntimeError('Fault during CDC reattachment')
            at = pending.find(b'NX769J DARWINBOOT')
            if at < 0:
                continue
            if (at > 4 * READ_LIMIT or (at and pending[at - 1] != 10) or
                    pending.count(b'NX769J DARWINBOOT') != 1):
                raise ValueError('Ambiguous CDC observer generation')
            if not expected.startswith(pending[at:at + len(expected)]):
                raise ValueError('Different 24A446 boot after CDC reattachment')
            if len(pending) >= at + len(expected):
                self._initial = bytes(pending)
                self._offset = at
                self._tail = self._initial[-16:]
                return
        raise TimeoutError('No matching 24A446 observer preamble')

    def read(self):
        if self._initial:
            result, self._initial = self._initial, b''
            return result
        data = self._reader.read()
        check = self._tail + data
        if b'NX769J DARWINBOOT' in check:
            raise RuntimeError('Additional observer generation')
        self._tail = check[-16:]
        return data

    @property
    def rx_fault(self):
        return self._reader.rx_fault

    def finish(self):
        return dict(self._reader.finish(), resumed=True, continuous=False,
                    observer_offset=self._offset, preamble_sha256=hashlib.sha256(self._signature).hexdigest())


@contextmanager
def resume_after_abort(first, failed, target, *, timeout=10, ports=None, serial_factory=None):
    """Passively reopen a lost MI_00 once, after the original handle closed.

    Keep the device lease, open a separate output file and cancel all scripted
    input. The caller retains its original thermal and capture deadlines.
    This helper never sends an EDL command or retries a failed read in place.
    """
    from nx769j_console_port import DUAL, dual_interface, identity, paired_ports
    if (not math.isfinite(timeout) or timeout <= 0 or failed.get('read_errno') != 995 or
            dual_interface(target) != 0 or not target.device):
        raise ValueError('Expected an aborted 24A446 console read')
    if ports is None or serial_factory is None:
        from serial import Serial
        from serial.tools.list_ports import comports
        ports = ports or comports
        serial_factory = serial_factory or Serial
    expected = boot_signature(first)
    cable = target.location.split(':', 1)[0]

    def present():
        found = paired_ports(ports())
        if any(identity(p) == (0x05c6, 0x9008) for p in found):
            raise RuntimeError('EDL present during reattachment')
        pair = [p for p in found if identity(p) == DUAL]
        if len(pair) < 2:
            return False
        if (len(pair) != 2 or {dual_interface(p) for p in pair} != {0, 2} or
                any(p.location.split(':', 1)[0] != cable for p in pair) or
                not any(p.device == target.device and dual_interface(p) == 0 for p in pair)):
            raise RuntimeError('Changed or ambiguous NX769J USB pair')
        return True

    deadline = time.monotonic() + timeout
    while not present():
        if time.monotonic() >= deadline:
            raise TimeoutError('Original NX769J USB pair did not return')
        time.sleep(.1)
    link = serial_factory(baudrate=115200, timeout=.25, write_timeout=1)
    link.port, link.dtr = target.device, False
    try:
        link.open()
        if not present():
            raise RuntimeError('Console changed during open')
        with CaptureReader(link) as reader:
            link.dtr = True
            segment = _ResumedConsole(reader, expected, deadline)
            if not present():
                raise RuntimeError('Console changed during identification')
            yield segment
    finally:
        link.close()


class PreviewGate:
    """Offer each fresh, complete MINI sequence to the image classifier at most once."""

    def __init__(self, index):
        self.index = Path(index)
        self._next = self._seen = 0
        self._signature = None

    def poll(self, now, *, after_seq=0, after_us=0, done=False):
        """Use host monotonic seconds for polling and device microseconds for gesture order."""
        if done or now < self._next:
            return None
        self._next = now + .2
        try:
            stat = self.index.stat()
            signature = stat.st_ino, stat.st_mtime_ns, stat.st_size
            if signature == self._signature:
                return None
            row = json.loads(self.index.read_bytes())
            self._signature = signature
            seq, us, age, name = row['seq'], row['sample_us'], row['age'], row['file']
            if (type(seq) is not int or seq <= max(after_seq, self._seen) or
                    type(us) is not int or us <= after_us or row.get('finished') or
                    row['bad_rows'] != 0 or type(age) not in (int, float) or not 0 <= age <= 22 or
                    not isinstance(name, str) or not name.endswith('.png') or Path(name).name != name):
                return None
        except (KeyError, OSError, TypeError, ValueError):
            return None
        self._seen = seq
        return row
