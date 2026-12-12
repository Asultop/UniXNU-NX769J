#!/usr/bin/env python3
"""Report what the download-mode device says, without trusting any vendor tool.

The flashing path stalled on a report from the vendor programmer that could mean three
different things. Reading the port directly separates them: a device that sends nothing is
not the same as one that answers a canned reply, and neither is the same as one that is
waiting for its own protocol to be opened by another program.

Usage: nx769j-edl-probe.py [--port COM10]   |   --selftest
"""
import argparse
import ctypes
import struct
import sys
import time
from ctypes import wintypes

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
MAXDWORD = 0xffffffff


class TIMEOUTS(ctypes.Structure):
    _fields_ = [('ReadIntervalTimeout', wintypes.DWORD),
                ('ReadTotalTimeoutMultiplier', wintypes.DWORD),
                ('ReadTotalTimeoutConstant', wintypes.DWORD),
                ('WriteTotalTimeoutMultiplier', wintypes.DWORD),
                ('WriteTotalTimeoutConstant', wintypes.DWORD)]


def open_port(name):
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    handle = k32.CreateFileW('\\\\.\\' + name, GENERIC_READ | GENERIC_WRITE, 0, None,
                             OPEN_EXISTING, 0, None)
    if handle == wintypes.HANDLE(-1).value or handle is None:
        raise OSError(ctypes.get_last_error(), 'CreateFile on %s' % name)
    k32.SetCommTimeouts(wintypes.HANDLE(handle),
                        ctypes.byref(TIMEOUTS(MAXDWORD, MAXDWORD, 900, 0, 2000)))
    return wintypes.HANDLE(handle), k32


def words(data):
    """The reply as little-endian 32-bit words, which is how the protocol is laid out."""
    count = len(data) // 4
    return struct.unpack('<%dI' % count, data[:count * 4])


def verdict(idle, replied, after_toggle):
    """One line saying which of the three states the device is in."""
    if after_toggle:
        return 'sent %d byte(s) after a line toggle, so it still speaks first' % len(after_toggle)
    if replied:
        return ('answers a canned %d byte reply and sends nothing itself: %s'
                % (len(replied), words(replied)))
    if idle:
        return 'sent %d byte(s) unprompted' % len(idle)
    return 'silent: no hello, and no reply to a command'


def selftest():
    assert verdict(b'', b'', b'').startswith('silent')
    canned = verdict(b'', struct.pack('<IIII', 4, 16, 13, 1), b'')
    assert 'canned 16 byte' in canned and '(4, 16, 13, 1)' in canned, canned
    assert verdict(b'', b'', b'\x01\x00').startswith('sent 2 byte(s) after a line toggle')
    assert words(struct.pack('<II', 2, 12)) == (2, 12)
    print('selftest ok')


def read_for(handle, k32, seconds):
    buffer = ctypes.create_string_buffer(8192)
    read = wintypes.DWORD(0)
    kept = bytearray()
    end = time.time() + seconds
    while time.time() < end:
        if not k32.ReadFile(handle, buffer, 8192, ctypes.byref(read), None):
            break
        if read.value:
            kept += buffer.raw[:read.value]
    return bytes(kept)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--port', default='COM10')
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    try:
        handle, k32 = open_port(args.port)
    except OSError as exc:
        print('open failed: %s' % exc)
        return 2
    idle = read_for(handle, k32, 2.0)
    ready = struct.pack('<III', 2, 12, 1)
    written = wintypes.DWORD(0)
    k32.WriteFile(handle, ready, len(ready), ctypes.byref(written), None)
    replied = read_for(handle, k32, 1.5)
    for code in (5, 6, 3, 4):
        k32.EscapeCommFunction(handle, code)
    after = read_for(handle, k32, 2.5)
    k32.CloseHandle(handle)
    print('idle %d, wrote %d, replied %d, after toggles %d'
          % (len(idle), written.value, len(replied), len(after)))
    print(verdict(idle, replied, after))
    return 0


if __name__ == '__main__':
    sys.exit(main())