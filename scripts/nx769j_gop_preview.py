#!/usr/bin/env python3
"""Extract checked 144x320 GOP previews from one supervised D94AP boot.cdc."""
import argparse
import hashlib
from pathlib import Path
import re
import struct
import zlib

from nx769j_cdc_boot import BOOT_LEASE, ObserverText

WIDTH, HEIGHT = 144, 320
ROW = re.compile(rb'NX769J FB ([1-5]) ([1-9]\d{0,9}) (0|[1-9]\d{0,2}) ([0-9a-f]{8}) ([0-9a-f]{576})\r?')


def previews(raw, *, on_incomplete=print):
    """Never stitch boots, different swaps or unverified rows into a frame."""
    if raw.count(BOOT_LEASE) != 1:
        raise ValueError('Expected one 24A446 boot with an armed watchdog')
    stream = ObserverText()
    text = stream.console(raw.split(BOOT_LEASE, 1)[1]) + stream.pending
    frames = {}
    for line in text.split(b'\n'):
        if not line.startswith(b'NX769J FB '):
            continue
        match = ROW.fullmatch(line)
        if not match:
            raise ValueError('Malformed preview row')
        sequence, copy, y = map(int, match.group(1, 2, 3))
        if copy > 0xffffffff or y >= HEIGHT:
            raise ValueError('Preview index out of range')
        pixels = bytes.fromhex(match[5].decode('ascii'))
        header = struct.pack('<III', sequence, copy, y)
        if zlib.crc32(header + pixels) != int(match[4], 16):
            raise ValueError(f'Bad CRC for preview {sequence}, row {y}')
        original, rows = frames.setdefault(sequence, (copy, {}))
        if copy != original or rows.setdefault(y, pixels) != pixels:
            raise ValueError(f'Conflicting preview {sequence}, row {y}')
    for sequence, (copy, rows) in sorted(frames.items()):
        if len(rows) != HEIGHT:
            on_incomplete(f'Incomplete preview {sequence}: {len(rows)}/{HEIGHT} rows. Skipping.')
            continue
        yield sequence, copy, b''.join(rows[y] for y in range(HEIGHT))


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
        frames = list(previews(args.capture.read_bytes()))
    except ValueError as exc:
        cli.error(str(exc))
    if not frames:
        cli.error('No complete GOP previews')
    from PIL import Image
    args.out.mkdir(parents=True, exist_ok=True)
    for sequence, copy, data in frames:
        dest = args.out / f'gop-{sequence}-copy-{copy}.png'
        image = Image.frombytes('RGB', (WIDTH, HEIGHT), rgb888(data))
        with dest.open('xb') as output:
            image.save(output, format='PNG')
        print(f'{dest} RGB565 sha256 {hashlib.sha256(data).hexdigest()}')


if __name__ == '__main__':
    main()
