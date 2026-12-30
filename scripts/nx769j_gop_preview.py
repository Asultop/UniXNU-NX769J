#!/usr/bin/env python3
"""Extract native 1116x2480 and older GOP previews from one supervised D94AP boot.cdc."""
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
V3_WIDTH, V3_HEIGHT = 1116, 2480
GEOMETRY = {1: (WIDTH, HEIGHT), 2: (V2_WIDTH, V2_HEIGHT), 3: (V3_WIDTH, V3_HEIGHT)}
TIMED_ROW = re.compile(rb'NX769J FB V[23] ([1-9]|1[0-2]) ([1-9]\d{0,9}) (0|[1-9]\d{0,19}) '
                       rb'(0|[1-9]\d{0,3}) ([1-9]\d{0,3}) ([0-9a-f]{8}) ([0-9a-f]{8,4464})\r?')


@dataclass(frozen=True)
class Frame:
    sequence: int
    copy: int
    us: int | None
    width: int
    height: int
    pixels: bytes


def _unpack_row(encoded, width):
    if len(encoded) == 2 * width:
        return encoded
    if len(encoded) % 4:
        raise ValueError('Truncated preview run')
    row = bytearray()
    for count, pixel in struct.iter_unpack('<H2s', encoded):
        if not count or len(row) + count * 2 > width * 2:
            raise ValueError('Invalid preview run')
        row.extend(pixel * count)
    if len(row) != 2 * width:
        raise ValueError('Short preview row')
    return bytes(row)


def captures(raw, *, on_incomplete=print):
    """A timestamp is the GOP sample instant, never a CDC receive time."""
    if raw.count(BOOT_LEASE) != 1:
        raise ValueError('Expected one 24A446 boot with an armed watchdog')
    stream = ObserverText()
    text = stream.console(raw.split(BOOT_LEASE, 1)[1]) + stream.pending
    yield from console_captures(text, on_incomplete=on_incomplete)


def console_captures(text, *, on_incomplete=print):
    """Decode validated rows from a single, already identified console stream."""
    frames = {}
    version = None
    for line in text.split(b'\n'):
        if not line.startswith(b'NX769J FB '):
            continue
        current = 3 if line.startswith(b'NX769J FB V3 ') else 2 if line.startswith(b'NX769J FB V2 ') else 1
        if version is not None and version != current:
            raise ValueError('Mixed GOP preview protocols')
        version = current
        width, height = GEOMETRY[version]
        match = (TIMED_ROW if version >= 2 else ROW).fullmatch(line)
        if not match:
            raise ValueError('Malformed preview row')
        sequence, copy = map(int, match.group(1, 2))
        if version == 2 and sequence > 5:
            raise ValueError('V2 preview sequence out of range')
        if version == 3 and sequence > 12:
            raise ValueError('V3 preview sequence out of range')
        if copy > 0xffffffff:
            raise ValueError('Preview copy out of range')
        if version >= 2:
            us, y, repeat = map(int, match.group(3, 4, 5))
            if us > 0xffffffffffffffff or y + repeat > height or len(match[7]) > 4 * width:
                raise ValueError('Preview timestamp, row range or payload out of bounds')
            header = struct.pack('<IIQII', sequence, copy, us, y, repeat)
            if version == 3:
                header += struct.pack('<II', width, height)
        else:
            us, y, repeat = None, int(match[3]), 1
            if y >= HEIGHT:
                raise ValueError('Preview row out of range')
            header = struct.pack('<III', sequence, copy, y)
        checksum, hexdata = match.groups()[-2:]
        encoded = bytes.fromhex(hexdata.decode('ascii'))
        if zlib.crc32(header + encoded) != int(checksum, 16):
            raise ValueError(f'Bad CRC for preview {sequence}, row {y}')
        pixels = _unpack_row(encoded, width) if version >= 2 else encoded
        original, stamp, rows = frames.setdefault(sequence, (copy, us, {}))
        if (copy, us) != (original, stamp):
            raise ValueError(f'Conflicting preview {sequence} metadata')
        for row in range(y, y + repeat):
            record = (y, repeat, pixels)
            if rows.setdefault(row, record) != record:
                raise ValueError(f'Conflicting preview {sequence}, row {row}')
    previous_copy = previous_us = -1
    for sequence, (copy, us, rows) in sorted(frames.items()):
        if us is not None:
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
