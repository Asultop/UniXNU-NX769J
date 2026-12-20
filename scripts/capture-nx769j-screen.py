#!/usr/bin/env python3
"""Receive one NX769J diagnostic panel snapshot. The handset never stores the image."""
import argparse
from hashlib import file_digest
import os
from pathlib import Path
import re
import secrets
import struct
import sys
import tempfile
import time
import zlib

from nx769j_console_port import is_console, paired_ports
from nx769j_cdc_watchdog import HostWatchdog

WIDTH, HEIGHT, CHUNK = 1116, 2480, 3072
SIDECAR_HEADER = re.compile(rb'NXSHOT1 ([0-9a-f]{64}) ([0-9a-f]{8})\n')


class Stream:
    def __init__(self, link, deadline, wd=None, *, console_out=None):
        self.link, self.deadline, self.buf = link, deadline, bytearray()
        self.wd = wd
        self.console_out = console_out

    def more(self, feed=True):
        if self.deadline is None:
            data = self.link.read(65536)
            if not data:
                raise ValueError('Truncated screenshot sidecar')
            self.buf.extend(data)
            return
        if time.monotonic() >= self.deadline:
            raise TimeoutError('No complete screenshot before timeout. Check the diagnostic image, boot flags and COM owner.')
        if self.wd and feed:
            self.wd.tick()
        self.buf.extend(self.link.read(min(max(1, self.link.in_waiting), 65536)))

    def console(self, length):
        if self.wd:
            self.wd.observe(self.buf[:length])
        if self.console_out is not None:
            self.console_out.extend(self.buf[:length])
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
        if self.console_out is not None:
            self.console_out.extend(b'\n')

    def take(self, n):
        while len(self.buf) < n:
            self.more()
        result = self.buf[:n]
        del self.buf[:n]
        return result


def read_frame(stream, token):
    pixels = bytearray()
    total = WIDTH * HEIGHT * 3
    while len(pixels) < total:
        # Live sessions can contain a stale response. A saved reply belongs to
        # exactly one request; never fold a foreign binary record into the log.
        if stream.deadline is None:
            stream.seek(b'\r\nNXSHOT1 ')
            if stream.take(9) != token + b' ':
                raise ValueError('Wrong screenshot token in sidecar')
        else:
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
    return pixels


def receive(link, token, timeout=90, watchdog=False):
    wd = HostWatchdog(link) if watchdog else None
    stream = Stream(link, time.monotonic() + timeout, wd)
    if wd:
        wd.tick()
        stream.wait_ack()
    request = b'NX769J SHOT1 ' + token + b'\n'
    if link.write(request) != len(request):
        raise OSError('Incomplete screenshot request')
    pixels = read_frame(stream, token)
    if wd:
        stream.wait_ack()
    return pixels


def console_digest(console):
    with console.open('rb') as log:
        return file_digest(log, 'sha256').hexdigest().encode('ascii')


def verify_sidecar(console, sidecar, *, console_out=None):
    """Return verified RGB pixels from a saved wire stream and its raw console log."""
    with sidecar.open('rb') as wire:
        header = SIDECAR_HEADER.fullmatch(wire.readline(82))
        if not header:
            raise ValueError('Invalid screenshot sidecar header')
        if console_digest(console) != header[1]:
            raise ValueError('Screenshot sidecar does not match the raw console log')
        stream = Stream(wire, None, console_out=console_out)
        pixels = read_frame(stream, header[2])
        # The wire tap may finish with console bytes or a final FEED ACK.
        tail = stream.buf + wire.read(65537)
        if len(tail) > 65536 or b'\r\nNXSHOT1 ' in tail:
            raise ValueError('Unexpected data after the last screenshot record')
        if console_out is not None:
            console_out.extend(tail)
        return pixels


class RecordingLink:
    def __init__(self, link, output):
        self.link = link
        self.output = output

    @property
    def in_waiting(self):
        return self.link.in_waiting

    def write(self, data):
        return self.link.write(data)

    def read(self, size):
        data = self.link.read(size)
        self.output.write(data)
        return data


def receive_recorded(link, token, sidecar, digest, watchdog=False):
    with sidecar.open('xb') as wire:
        wire.write(b'NXSHOT1 ' + digest + b' ' + token + b'\n')
        return receive(RecordingLink(link, wire), token, watchdog=watchdog)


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


def console_ports(port=None):
    from serial.tools import list_ports
    return [item for item in paired_ports(list_ports.comports()) if is_console(item)
            and (not port or item.device.casefold() == port.casefold())]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', help='restrict auto-detection to this COM port')
    parser.add_argument('--watchdog', action='store_true', help='feed and check the watchdog on this same link')
    parser.add_argument('--console-log', type=Path, help='closed raw console log from the same boot')
    parser.add_argument('--sidecar', type=Path, help='save the raw screenshot reply in a new file')
    parser.add_argument('--replay', action='store_true', help='verify a saved sidecar; never open a serial port')
    parser.add_argument('--out', type=Path, required=True, help='destination PNG, replaced only after validation')
    args = parser.parse_args()
    if (args.console_log is None) != (args.sidecar is None):
        parser.error('--console-log and --sidecar must be supplied together')
    if args.sidecar and len({p.resolve() for p in (args.console_log, args.sidecar, args.out)}) != 3:
        parser.error('The console log, sidecar and PNG must be different files')
    if args.replay:
        if not args.sidecar or args.port or args.watchdog:
            parser.error('--replay requires --console-log and --sidecar, without serial options')
        pixels = verify_sidecar(args.console_log, args.sidecar)
        save_png(args.out, pixels)
        print(f'{args.out}: {WIDTH} x {HEIGHT} RGB, all records verified against {args.console_log}')
        return
    digest = console_digest(args.console_log) if args.sidecar else None
    import serial
    ports = console_ports(args.port)
    if len(ports) != 1:
        raise RuntimeError('Expected one NX769J-20F66 CDC device (1209:316d), not an EDL port.')
    token = secrets.token_hex(4).encode('ascii')
    with serial.Serial(ports[0].device, 115200, timeout=0.15, write_timeout=2) as link:
        if args.sidecar:
            pixels = receive_recorded(link, token, args.sidecar, digest, watchdog=args.watchdog)
        else:
            pixels = receive(link, token, watchdog=args.watchdog)
    save_png(args.out, pixels)
    print(f'{args.out}: {WIDTH} x {HEIGHT} RGB, all records verified')


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, ValueError, ImportError) as exc:
        sys.exit(str(exc))
