#!/usr/bin/env python3
"""Whether two panel captures actually differ, which is how a running compositor is told from a stalled one.

Byte comparison is not enough: two encoders can differ in metadata while the picture is the same, and a
software compositor that never redraws can still be asked twice. What matters is how many pixels moved.
"""
import argparse
import struct
import sys
import zlib
from pathlib import Path

SIGNATURE = b'\x89PNG\r\n\x1a\n'
CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}


def read_png(path):
    """Width, height, channels, pixels -- 8-bit, non-interlaced, which is what the capture writes."""
    data = Path(path).read_bytes()
    if not data.startswith(SIGNATURE):
        raise SystemExit('%s: not a PNG' % path)
    at, head, body = 8, None, b''
    while at < len(data):
        length = struct.unpack('>I', data[at:at + 4])[0]
        kind = data[at + 4:at + 8]
        chunk = data[at + 8:at + 8 + length]
        at += 12 + length
        if kind == b'IHDR':
            head = struct.unpack('>IIBBBBB', chunk)
        elif kind == b'IDAT':
            body += chunk
        elif kind == b'IEND':
            break
    if head is None:
        raise SystemExit('%s: no header' % path)
    width, height, depth, colour, _, _, interlace = head
    if depth != 8 or interlace != 0 or colour not in CHANNELS:
        raise SystemExit('%s: %d-bit colour type %d interlace %d is not read here'
                         % (path, depth, colour, interlace))
    channels = CHANNELS[colour]
    raw = zlib.decompress(body)
    stride = width * channels
    out = bytearray(stride * height)
    prior = bytearray(stride)
    at = 0
    for row in range(height):
        kind = raw[at]
        at += 1
        line = bytearray(raw[at:at + stride])
        at += stride
        if kind == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif kind == 2:
            for i in range(stride):
                line[i] = (line[i] + prior[i]) & 0xFF
        elif kind == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prior[i]) >> 1)) & 0xFF
        elif kind == 4:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                up = prior[i]
                ul = prior[i - channels] if i >= channels else 0
                p = left + up - ul
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - ul)
                pred = left if (pa <= pb and pa <= pc) else (up if pb <= pc else ul)
                line[i] = (line[i] + pred) & 0xFF
        elif kind != 0:
            raise SystemExit('%s: filter %d at row %d' % (path, kind, row))
        out[row * stride:(row + 1) * stride] = line
        prior = line
    return width, height, channels, bytes(out)


def delta(first, second):
    """Fraction of pixels that moved, and the largest channel difference seen."""
    aw, ah, ac, ap = read_png(first)
    bw, bh, bc, bp = read_png(second)
    if (aw, ah) != (bw, bh) or ac != bc:
        return None, None, 'geometry differs: %dx%dx%d against %dx%dx%d' % (aw, ah, ac, bw, bh, bc)
    moved = 0
    largest = 0
    for pixel in range(aw * ah):
        base = pixel * ac
        if ap[base:base + ac] != bp[base:base + ac]:
            moved += 1
            for channel in range(ac):
                gap = abs(ap[base + channel] - bp[base + channel])
                if gap > largest:
                    largest = gap
    return moved / float(aw * ah), largest, None


def verdict(fraction, largest, threshold):
    """Three outcomes, because 'a few pixels moved' is neither a redraw nor a stalled frame."""
    if fraction is None:
        return 'unreadable'
    if fraction >= threshold:
        return 'advanced'
    if fraction == 0:
        return 'identical'
    return 'static'


def write_png(path, width, height, pixels, channels=3):
    """Only for the fixtures: filter 0 rows, which the reader is expected to handle."""
    raw = b''.join(b'\x00' + pixels[row * width * channels:(row + 1) * width * channels]
                   for row in range(height))

    def chunk(kind, body):
        return (struct.pack('>I', len(body)) + kind + body
                + struct.pack('>I', zlib.crc32(kind + body) & 0xFFFFFFFF))

    Path(path).write_bytes(SIGNATURE
                           + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6 if channels == 4 else 2,
                                                        0, 0, 0))
                           + chunk(b'IDAT', zlib.compress(raw))
                           + chunk(b'IEND', b''))


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as scratch:
        scratch = Path(scratch)
        blank = bytes([20, 30, 40] * 8 * 6)
        same = bytes([20, 30, 40] * 8 * 6)
        one = bytearray(blank)
        one[(2 * 8 + 3) * 3:(2 * 8 + 3) * 3 + 3] = b'\xff\xff\xff'      # a single pixel on row 2
        some = bytearray(blank)
        for pixel in range(8):                                          # a whole row of 8
            some[(1 * 8 + pixel) * 3:(1 * 8 + pixel) * 3 + 3] = b'\x00\x00\x00'
        a, b, c = scratch / 'a.png', scratch / 'b.png', scratch / 'c.png'
        write_png(a, 8, 6, blank)
        write_png(b, 8, 6, same)
        write_png(c, 8, 6, some)
        assert read_png(a)[:3] == (8, 6, 3), read_png(a)[:3]
        # Blank against blank is identical, and that is the reading that means "nothing redrew".
        assert verdict(*delta(a, b)[:2], 0.001) == 'identical'
        # One pixel of forty-eight is a real change and a tiny fraction; the threshold decides.
        write_png(scratch / 'one.png', 8, 6, bytes(one))
        fraction, largest, note = delta(a, scratch / 'one.png')
        assert note is None and fraction == 1 / 48.0 and largest == 235, (fraction, largest)
        assert verdict(fraction, largest, 0.001) == 'advanced'
        assert verdict(fraction, largest, 0.5) == 'static'
        fraction, _, _ = delta(a, c)
        assert fraction == 8 / 48.0, fraction
        # Different geometry is not a difference, it is a mispaired capture.
        write_png(scratch / 'w.png', 4, 6, bytes([0, 0, 0] * 24))
        assert delta(a, scratch / 'w.png')[2] is not None
        assert verdict(*delta(a, scratch / 'w.png')[:2], 0.001) == 'unreadable'
    print('selftest ok')


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('first', nargs='?')
    ap.add_argument('second', nargs='?')
    ap.add_argument('--threshold', type=float, default=0.001,
                    help='fraction of pixels that has to move to call the frame advanced')
    ap.add_argument('--selftest', action='store_true')
    args = ap.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    if not args.first or not args.second:
        ap.error('two captures are needed: one during an animation, one a moment later')
    fraction, largest, note = delta(args.first, args.second)
    if note:
        print(note)
        return 2
    print('%s against %s: %.4f%% of pixels moved, largest channel difference %d'
          % (Path(args.first).name, Path(args.second).name, fraction * 100.0, largest))
    print('S2 reading: %s' % verdict(fraction, largest, args.threshold))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
