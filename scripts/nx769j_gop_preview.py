#!/usr/bin/env python3
"""Extract timed 558x1240 and legacy 144x320 GOP previews from one supervised D94AP boot.cdc."""
import argparse
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import struct
import zlib

from nx769j_cdc_boot import BOOT_LEASE, ObserverText

WIDTH, HEIGHT = 144, 320
ROW = re.compile(rb'NX769J FB ([1-5]) ([1-9]\d{0,9}) (0|[1-9]\d{0,2}) ([0-9a-f]{8}) ([0-9a-f]{576})\r?')
V2_WIDTH, V2_HEIGHT = 558, 1240
ROW_V2 = re.compile(rb'NX769J FB V2 ([1-5]) ([1-9]\d{0,9}) (0|[1-9]\d{0,19}) '
                    rb'(0|[1-9]\d{0,3}) ([1-9]\d{0,3}) ([0-9a-f]{8}) ([0-9a-f]{8,2232})\r?')


@dataclass(frozen=True)
class Frame:
    sequence: int
    copy: int
    us: int | None
    width: int
    height: int
    pixels: bytes


def _unpack_row(encoded):
    if len(encoded) == 2 * V2_WIDTH:
        return encoded
    if len(encoded) % 4:
        raise ValueError('Truncated preview run')
    row = bytearray()
    for count, pixel in struct.iter_unpack('<H2s', encoded):
        if not count or len(row) + count * 2 > V2_WIDTH * 2:
            raise ValueError('Invalid preview run')
        row.extend(pixel * count)
    if len(row) != 2 * V2_WIDTH:
        raise ValueError('Short preview row')
    return bytes(row)


def captures(raw, *, on_incomplete=print):
    """A timestamp is the GOP sample instant, never a CDC receive time."""
    if raw.count(BOOT_LEASE) != 1:
        raise ValueError('Expected one 24A446 boot with an armed watchdog')
    stream = ObserverText()
    text = stream.console(raw.split(BOOT_LEASE, 1)[1]) + stream.pending
    frames = {}
    version = None
    for line in text.split(b'\n'):
        if not line.startswith(b'NX769J FB '):
            continue
        v2 = line.startswith(b'NX769J FB V2 ')
        if version is not None and version != v2:
            raise ValueError('Mixed GOP preview protocols')
        version = v2
        match = (ROW_V2 if v2 else ROW).fullmatch(line)
        if not match:
            raise ValueError('Malformed preview row')
        sequence, copy = map(int, match.group(1, 2))
        if copy > 0xffffffff:
            raise ValueError('Preview copy out of range')
        if v2:
            us, y, repeat = map(int, match.group(3, 4, 5))
            if us > 0xffffffffffffffff or y + repeat > V2_HEIGHT:
                raise ValueError('Preview timestamp or row range out of bounds')
            header = struct.pack('<IIQII', sequence, copy, us, y, repeat)
        else:
            us, y, repeat = None, int(match[3]), 1
            if y >= HEIGHT:
                raise ValueError('Preview row out of range')
            header = struct.pack('<III', sequence, copy, y)
        checksum, hexdata = match.groups()[-2:]
        encoded = bytes.fromhex(hexdata.decode('ascii'))
        if zlib.crc32(header + encoded) != int(checksum, 16):
            raise ValueError(f'Bad CRC for preview {sequence}, row {y}')
        pixels = _unpack_row(encoded) if v2 else encoded
        original, stamp, rows = frames.setdefault(sequence, (copy, us, {}))
        if (copy, us) != (original, stamp):
            raise ValueError(f'Conflicting preview {sequence} metadata')
        for row in range(y, y + repeat):
            record = (y, repeat, pixels)
            if rows.setdefault(row, record) != record:
                raise ValueError(f'Conflicting preview {sequence}, row {row}')
    width, height = (V2_WIDTH, V2_HEIGHT) if version else (WIDTH, HEIGHT)
    previous_copy = previous_us = -1
    for sequence, (copy, us, rows) in sorted(frames.items()):
        if version:
            if copy <= previous_copy or us < previous_us:
                raise ValueError('Non-monotonic GOP captures')
            previous_copy, previous_us = copy, us
        if len(rows) != height:
            on_incomplete(f'Incomplete preview {sequence}: {len(rows)}/{height} rows. Skipping.')
            continue
        yield Frame(sequence, copy, us, width, height, b''.join(rows[y][2] for y in range(height)))


def previews(raw, *, on_incomplete=print):
    """Legacy tuple API. Use captures() for dimensions and device times."""
    for frame in captures(raw, on_incomplete=on_incomplete):
        yield frame.sequence, frame.copy, frame.pixels


def rgb888(data):
    result = bytearray()
    for value, in struct.iter_unpack('<H', data):
        red, green, blue = value >> 11, value >> 5 & 63, value & 31
        result.extend((red * 255 // 31, green * 255 // 63, blue * 255 // 31))
    return bytes(result)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('capture', type=Path)
    cli.add_argument('--out', type=Path, required=True, help='Output directory. Existing PNGs are not overwritten.')
    args = cli.parse_args()
    try:
        frames = list(captures(args.capture.read_bytes()))
    except ValueError as exc:
        cli.error(str(exc))
    if not frames:
        cli.error('No complete GOP previews')
    from PIL import Image
    args.out.mkdir(parents=True, exist_ok=True)
    for frame in frames:
        sequence, copy, data = frame.sequence, frame.copy, frame.pixels
        dest = args.out / f'gop-{sequence}-copy-{copy}.png'
        image = Image.frombytes('RGB', (frame.width, frame.height), rgb888(data))
        with dest.open('xb') as output:
            image.save(output, format='PNG')
        stamp = f'{frame.us} us' if frame.us is not None else 'unknown (legacy)'
        print(f'{dest} {frame.width}x{frame.height} device time {stamp} RGB565 sha256 {hashlib.sha256(data).hexdigest()}')


if __name__ == '__main__':
    main()
