#!/usr/bin/env python3
"""Ask a live handset for a panel frame and report what came back.

The gadget answers a request line with a record stream that starts \\r\\nNXSHOT1 <token>,
so a token in the answer proves the kernel's USB worker is reading and its screenshot path
is reached. Silence proves neither. The port is opened without touching DTR, because the
device rejects that and a library that sets it cannot open at all.

Usage: nx769j-shot-probe.py [COM7] [--seconds 20]   |   --selftest
"""
import argparse
import ctypes
import sys
import time
from ctypes import wintypes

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


def open_port(name):
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    path = chr(92) * 2 + "." + chr(92) + name
    handle = k32.CreateFileW(path, GENERIC_READ | GENERIC_WRITE, 0, None,
                             OPEN_EXISTING, 0, None)
    if handle == wintypes.HANDLE(-1).value or handle is None:
        raise OSError(ctypes.get_last_error(), 'CreateFile on %s' % name)
    # A write with both write timeouts zero waits for ever, and a gadget that is not
    # draining its endpoint never returns: one second per write keeps the probe bounded.
    timeouts = COMMTIMEOUTS(MAXDWORD, MAXDWORD, 800, 0, 1000)
    if not k32.SetCommTimeouts(wintypes.HANDLE(handle), ctypes.byref(timeouts)):
        raise OSError(ctypes.get_last_error(), 'SetCommTimeouts on %s' % name)
    return handle, k32


def request(token):
    return b'NX769J SHOT1 ' + token + b'\n'


def verdict(data, token):
    """One line saying what an answer means."""
    mark = b'\r\nNXSHOT1 ' + token + b' '
    at = data.find(mark)
    if at >= 0:
        return 'answered: the token came back after %d byte(s), so the worker read the request' % at
    if not data:
        return 'silent: nothing came back, so the worker did not read the request or did not reach the path'
    if b'NX769J' in data:
        return 'console: %d byte(s) and no token, first line %r' % (data.count(b'\n') + 1, data[:40])
    return 'unrelated: %d byte(s) and no token' % len(data)


def selftest():
    token = b'0badc0de'
    assert request(token) == b'NX769J SHOT1 0badc0de\n', request(token)
    hit = verdict(b'junk\r\nNXSHOT1 0badc0de 1116 2480\r\n', token)
    assert hit.startswith('answered: the token came back after 4 byte(s)'), hit
    assert verdict(b'', token).startswith('silent:')
    other = verdict(b'\r\nNXSHOT1 ffffffff 1116 2480\r\n', token)
    assert other.startswith('unrelated:'), other
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('port', nargs='?', default='COM7')
    cli.add_argument('--seconds', type=float, default=20.0)
    cli.add_argument('--token', default='0badc0de')
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    token = args.token.encode('ascii')[:8]
    try:
        handle, k32 = open_port(args.port)
    except OSError as exc:
        print('open failed: %s' % exc)
        return 2
    line = request(token)
    written = wintypes.DWORD(0)
    ok = k32.WriteFile(wintypes.HANDLE(handle), line, len(line), ctypes.byref(written), None)
    print('write %s: %d of %d byte(s)' % ('ok' if ok else 'failed', written.value, len(line)))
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
    print(verdict(bytes(kept), token))
    return 0


if __name__ == '__main__':
    sys.exit(main())