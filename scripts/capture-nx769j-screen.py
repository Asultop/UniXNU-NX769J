#!/usr/bin/env python3
"""Receive one NX769J diagnostic panel snapshot. The handset never stores the image."""
import argparse
import os
from pathlib import Path
import re
import secrets
import struct
import sys
import tempfile
import time
import zlib

from nx769j_console_port import is_console
from nx769j_cdc_watchdog import HostWatchdog

WIDTH, HEIGHT, CHUNK = 1116, 2480, 3072


class Stream:
    def __init__(self, link, deadline, wd=None):
        self.link, self.deadline, self.buf = link, deadline, bytearray()
        self.wd = wd

    def more(self, feed=True):
        if time.monotonic() >= self.deadline:
            raise TimeoutError('No complete screenshot before timeout. Check the diagnostic image, boot flags and COM owner.')
        if self.wd and feed:
            self.wd.tick()
        self.buf.extend(self.link.read(min(max(1, self.link.in_waiting), 65536)))

    def console(self, length):
        if self.wd:
            self.wd.observe(self.buf[:length])
        del self.buf[:length]

    def wait_ack(self):
        while self.wd.pending:
            self.console(len(self.buf))
            if self.wd.pending:
                self.more(feed=False)

    def seek(self, marker):
        while (pos := self.buf.find(marker)) < 0:
            self.console(max(0, len(self.buf) - len(marker) + 1))
            self.more()
        self.console(pos)
        del self.buf[:len(marker)]
        if self.wd:
            self.wd.tail = b''  # Never match across a binary record.

    def take(self, n):
        while len(self.buf) < n:
            self.more()
        result = self.buf[:n]
        del self.buf[:n]
        return result


def receive(link, token, timeout=90, watchdog=False):
    wd = HostWatchdog(link) if watchdog else None
    stream = Stream(link, time.monotonic() + timeout, wd)
    if wd:
        wd.tick()
        stream.wait_ack()
    request = b'NX769J SHOT1 ' + token + b'\n'
    if link.write(request) != len(request):
        raise OSError('Incomplete screenshot request')
    pixels = bytearray()
    total = WIDTH * HEIGHT * 3
    while len(pixels) < total:
        stream.seek(b'\r\nNXSHOT1 ' + token + b' ')
        start = stream.take(8)
        if start == b'NOTREADY':
            raise RuntimeError('Handset has no captured panel frame (display not ready or allocation failed).')
        rest = stream.take(11)
        if not re.fullmatch(rb'[0-9a-f]{8} [0-9a-f]{8}\r\n', start + rest):
            raise ValueError('Invalid screenshot header')
        if int(start, 16) != len(pixels):
            raise ValueError('Missing, duplicate or out-of-order screenshot record')
        data = stream.take(min(CHUNK, total - len(pixels)))
        if zlib.crc32(data) != int(rest[1:9], 16):
            raise ValueError('Screenshot CRC mismatch')
        pixels.extend(data)
    if wd:
        stream.wait_ack()
    return pixels


def save_png(path, pixels):
    if len(pixels) != WIDTH * HEIGHT * 3:
        raise ValueError('Incomplete RGB frame')

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

    stride = WIDTH * 3
    rows = b''.join(b'\0' + pixels[i:i + stride] for i in range(0, len(pixels), stride))
    header = struct.pack('>IIBBBBB', WIDTH, HEIGHT, 8, 2, 0, 0, 0)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
            f.write(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))
        os.replace(tmp, path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', help='restrict auto-detection to this COM port')
    parser.add_argument('--watchdog', action='store_true', help='feed and check the watchdog on this same link')
    parser.add_argument('--out', type=Path, required=True, help='destination PNG, replaced only after validation')
    args = parser.parse_args()
    import serial
    from serial.tools import list_ports
    ports = [p for p in list_ports.comports() if is_console(p) and
             (not args.port or p.device.casefold() == args.port.casefold())]
    if len(ports) != 1:
        raise RuntimeError('Expected one NX769J-20F66 CDC device (1209:316d), not an EDL port.')
    with serial.Serial(ports[0].device, 115200, timeout=0.15, write_timeout=2) as link:
        pixels = receive(link, secrets.token_hex(4).encode('ascii'), watchdog=args.watchdog)
    save_png(args.out, pixels)
    print(f'{args.out}: {WIDTH} x {HEIGHT} RGB, all records verified')


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, ValueError, ImportError) as exc:
        sys.exit(str(exc))
