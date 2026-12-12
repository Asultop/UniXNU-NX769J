#!/usr/bin/env python3
"""Send one console command to the NX769J and report whether it answers.

The console recognises three command lines - NX769J SPMI, NX769J BATT and NX769J KEY - and
answers them with IOLog lines. A port that opens and reads nothing may still be a live kernel
that has nothing to say; a command that produces a reply separates that from a wedged one,
and the reply itself is evidence about the hardware.

The port is opened directly because opening it through a serial library fails on DTR, and the
line is written without touching the line discipline for the same reason.

Usage: nx769j-console-send.py 'NX769J SPMI r 13 10 4' [--port COM7] [--seconds 4]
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


class TIMEOUTS(ctypes.Structure):
    _fields_ = [('ReadIntervalTimeout', wintypes.DWORD),
                ('ReadTotalTimeoutMultiplier', wintypes.DWORD),
                ('ReadTotalTimeoutConstant', wintypes.DWORD),
                ('WriteTotalTimeoutMultiplier', wintypes.DWORD),
                ('WriteTotalTimeoutConstant', wintypes.DWORD)]


def open_rw(name):
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    handle = k32.CreateFileW('\\\\.\\' + name, GENERIC_READ | GENERIC_WRITE, 0, None,
                             OPEN_EXISTING, 0, None)
    if handle == wintypes.HANDLE(-1).value or handle is None:
        raise OSError(ctypes.get_last_error(), 'CreateFile on %s' % name)
    if not k32.SetCommTimeouts(wintypes.HANDLE(handle),
                               ctypes.byref(TIMEOUTS(MAXDWORD, MAXDWORD, 800, 0, 4000))):
        raise OSError(ctypes.get_last_error(), 'SetCommTimeouts on %s' % name)
    return handle, k32


def verdict(sent, reply, wrote=None):
    # Whether the write was accepted decides what silence means. A device that refuses the
    # write is not servicing its endpoints; one that accepts it and answers nothing is.
    if wrote == 0:
        return 'no answer: the write failed, so the device is not taking host data'
    if not reply:
        return 'no answer: %r was accepted and the kernel said nothing' % sent
    if b'NX769J' in reply:
        return 'answered: %d byte(s), %d NX769J line(s)' % (len(reply), reply.count(b'NX769J'))
    return 'spoke without an NX769J line: %r' % reply[:60]


def selftest():
    assert verdict('X', b'', 0).startswith('no answer: the write failed'), verdict('X', b'', 0)
    assert verdict('X', b'', 19).startswith('no answer'), verdict('X', b'', 19)
    assert 'accepted and the kernel said nothing' in verdict('X', b'', 19)
    assert verdict('X', b'NX769J SPMI 13 r 10: 00 40\n', 19).startswith('answered'), 'answered'
    assert verdict('X', b'noise', 19).startswith('spoke without'), verdict('X', b'noise', 19)
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('line', nargs='?')
    cli.add_argument('--port', default='COM7')
    cli.add_argument('--seconds', type=float, default=4.0)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    if not args.line:

        print('nothing to send: pass a command line')

        return 2

    payload = (args.line.rstrip('\r\n') + '\r\n').encode()
    handle, k32 = open_rw(args.port)
    written = wintypes.DWORD(0)
    ok = k32.WriteFile(wintypes.HANDLE(handle), payload, len(payload),
                       ctypes.byref(written), None)
    print('wrote %d of %d byte(s): %s' % (written.value, len(payload),
                                          'accepted' if ok else 'WriteFile failed %d' % ctypes.get_last_error()))
    buffer = ctypes.create_string_buffer(8192)
    read = wintypes.DWORD(0)
    reply = bytearray()
    deadline = time.time() + args.seconds
    while time.time() < deadline:
        if not k32.ReadFile(wintypes.HANDLE(handle), buffer, 8192, ctypes.byref(read), None):
            print('read failed: %d' % ctypes.get_last_error())
            break
        if read.value:
            reply += buffer.raw[:read.value]
    k32.CloseHandle(wintypes.HANDLE(handle))
    print(verdict(args.line, bytes(reply), written.value))
    if reply:
        sys.stdout.write(reply.decode('ascii', 'replace'))
    return 0 if reply else 1


if __name__ == '__main__':
    sys.exit(main())