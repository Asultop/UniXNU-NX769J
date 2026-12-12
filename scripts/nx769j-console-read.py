#!/usr/bin/env python3
"""Read the NX769J console from a Windows COM port without configuring it.
"""
import argparse
import ctypes
import re
import sys
import time
from ctypes import wintypes
from pathlib import Path

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
MAXDWORD = 0xffffffff


class COMMTIMEOUTS(ctypes.Structure):
    _fields_ = [('ReadIntervalTimeout', wintypes.DWORD),
                ('ReadTotalTimeoutMultiplier', wintypes.DWORD),
                ('ReadTotalTimeoutConstant', wintypes.DWORD),
                ('WriteTotalTimeoutMultiplier', wintypes.DWORD),
                ('WriteTotalTimeoutConstant', wintypes.DWORD)]


def open_port(name, writable=False):
    """Open \\\\.\\NAME for reading. Returns (handle, kernel32) or raises OSError."""
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    access = GENERIC_READ | (GENERIC_WRITE if writable else 0)
    handle = k32.CreateFileW('\\\\?\\'.replace('?', '.') + name, access, 0, None,
                             OPEN_EXISTING, 0, None)
    if handle == wintypes.HANDLE(-1).value or handle is None:
        raise OSError(ctypes.get_last_error(), 'CreateFile on %s' % name)
    timeouts = COMMTIMEOUTS(MAXDWORD, MAXDWORD, 800, 0, 0)
    if not k32.SetCommTimeouts(wintypes.HANDLE(handle), ctypes.byref(timeouts)):
        raise OSError(ctypes.get_last_error(), 'SetCommTimeouts on %s' % name)
    return handle, k32


LINE = re.compile(rb'NX769J [A-Za-z0-9 ]+:?')


def verdict(data):
    """One line saying what a capture of these bytes means."""
    if not data:
        return 'silent: the port opened and nothing arrived, so the kernel is not printing'
    marks = [m.group(0).decode('ascii', 'replace').strip() for m in LINE.finditer(data)]
    if marks:
        return 'spoke: %d byte(s), %d NX769J line(s), first %s' % (len(data), len(marks), marks[0])
    return 'spoke: %d byte(s) and no NX769J line in them' % len(data)


def selftest():
    assert verdict(b'') == 'silent: the port opened and nothing arrived, so the kernel is not printing'
    said = verdict(b'boot\nNX769J CDC poll 1s dsts=82ac28\n')
    assert said.startswith('spoke: ') and ', 1 NX769J line(s)' in said, said
    assert 'first NX769J CDC poll' in said, said
    assert verdict(b'hello').startswith('spoke: 5 byte(s) and no NX769J line'), verdict(b'hello')
    assert COMMTIMEOUTS(1, 2, 3, 4, 5).ReadTotalTimeoutConstant == 3
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('port', nargs='?', default='COM7')
    cli.add_argument('--seconds', type=float, default=10.0)
    cli.add_argument('--out')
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
    buffer = ctypes.create_string_buffer(8192)
    read = wintypes.DWORD(0)
    kept = bytearray()
    deadline = time.time() + args.seconds
    while time.time() < deadline:
        if not k32.ReadFile(wintypes.HANDLE(handle), buffer, 8192, ctypes.byref(read), None):
            print('read failed: %d' % ctypes.get_last_error())
            break
        if read.value:
            kept += buffer.raw[:read.value]
    k32.CloseHandle(wintypes.HANDLE(handle))
    print(verdict(bytes(kept)))
    if args.out and kept:
        Path(args.out).write_bytes(bytes(kept))
        print('wrote %s' % args.out)
    return 0


if __name__ == '__main__':
    sys.exit(main())