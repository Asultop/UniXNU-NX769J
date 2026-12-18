"""Fit the NX769J WCN7850 data files in the original 128 MiB payload."""
from pathlib import Path
import hashlib
import runpy
import struct
import zlib

PAGE = 4096
LIMIT = 256 << 20
BASE = 'ede64c080d0b128d5202757d3f0520eb3c0f139f1474a1dfc3a63b9937e62fbb'
PREFIX = 'firmware/ath12k/WCN7850/hw2.0/'
SIZES = {'amss.bin': 6365248, 'm3.bin': 299660, 'board.bin': 88704, 'regdb.bin': 24278, 'Notice.txt': 142991}
SOURCE = runpy.run_path(str(Path(__file__).with_name('prepare-nx769j-wifi-inputs.py')))
PINS = {name: pair[1] for name, pair in SOURCE['KIWI'].items()} | SOURCE['LINUX_FILES']
MARKER = 'NX769J sparse kernel verified'.encode('utf-16le')


def require(test, message):
    if not test:
        raise ValueError(message)


def pack(raw):
    """Encode only nonzero pages as DarwinBoot DBRDISK1 extents."""
    require(0 < len(raw) <= LIMIT and not len(raw) % PAGE, 'Unaligned kernel size')
    runs = []
    zero = bytes(PAGE)
    for off in range(0, len(raw), PAGE):
        if raw[off:off+PAGE] == zero:
            continue
        if runs and sum(runs[-1]) == off:
            runs[-1][1] += PAGE
        else:
            runs.append([off, PAGE])
    require(runs, 'Empty kernel')
    header = struct.pack('<8sIIQQ', b'DBRDISK1', 1, PAGE, len(raw), len(runs))
    table = b''.join(struct.pack('<QQ', *run) for run in runs)
    require(len(header) + len(table) + sum(n for _, n in runs) < len(raw), 'No sparse kernel gain')
    return b''.join([header, table, *(memoryview(raw)[off:off+n] for off, n in runs)])


def expand(blob):
    require(32 <= len(blob) < LIMIT, 'Invalid sparse input')
    tag, version, page, size, count = struct.unpack_from('<8sIIQQ', blob)
    cursor = 32 + 16 * count
    require((tag, version, page) == (b'DBRDISK1', 1, PAGE) and len(blob) < size <= LIMIT and
            size % PAGE == 0 and 0 < count <= 65536 and cursor <= len(blob), 'Invalid sparse header')
    spans = []
    end = 0
    for off, length in struct.iter_unpack('<QQ', blob[32:cursor]):
        require(off >= end and length > 0 and (off | length) % PAGE == 0 and off + length <= size and
                cursor + length <= len(blob), 'Invalid sparse extent')
        spans.append((off, length, cursor))
        end = off + length
        cursor += length
    require(cursor == len(blob), 'Trailing sparse data')
    raw = bytearray(size)
    for off, length, cursor in spans:
        raw[off:off+length] = memoryview(blob)[cursor:cursor+length]
    return raw


def firmware_header():
    """Use one set of file sizes and hashes for the packer and the XNU reader."""
    require(SIZES.keys() == PINS.keys(), 'Wrong WCN7850 file set')
    lines = []
    for name, size in SIZES.items():
        if name == 'Notice.txt':
            continue
        digest = ','.join(f'0x{x:02x}' for x in bytes.fromhex(PINS[name]))
        member = name.split('.')[0]
        lines.append(f'{{"/private/var/ngpu/{PREFIX}{name}",{size},{{{digest}}},&Resources::{member}}},')
    return '\n'.join(lines) + '\n'


def padded(data):
    return data + bytes(-len(data) % 8)


def with_firmware(base, directory):
    # The pinned original contains eleven entries. Preserve all compressed
    # signed executables, metadata and paths byte for byte.
    require(hashlib.sha256(base).hexdigest() == BASE, 'Expected signed 24A446 addon')
    require(struct.unpack_from('<8sIIQ', base) == (b'NGPUADD2', 11, 0, len(base)) and
            PREFIX.encode() not in base, 'Unexpected addon layout')
    extra = bytearray()
    for name, size in SIZES.items():
        source = directory / name
        require(source.is_file() and not source.is_symlink() and source.stat().st_size == size,
                'Invalid WCN7850 file ' + name)
        data = source.read_bytes()
        require(len(data) == size and hashlib.sha256(data).hexdigest() == PINS[name], 'Wrong ' + name)
        packed = zlib.compress(data, 9)
        path = (PREFIX + name).encode() + b'\0'
        extra.extend(struct.pack('<IIQQ', len(path), 0o644, len(data), len(packed)))
        extra.extend(padded(path))
        extra.extend(padded(packed))
    return struct.pack('<8sIIQ', b'NGPUADD2', 11 + len(SIZES), 0, len(base) + len(extra)) + base[24:] + extra


def verify_addon(data):
    require(3900296 < len(data) <= 64 << 20, 'Invalid addon size')
    require(struct.unpack_from('<8sIIQ', data) == (b'NGPUADD2', 11 + len(SIZES), 0, len(data)),
            'Invalid extended addon')
    pos = 3900296
    base = struct.pack('<8sIIQ', b'NGPUADD2', 11, 0, pos) + data[24:pos]
    require(hashlib.sha256(base).hexdigest() == BASE, 'Signed addon changed')
    for name, size in SIZES.items():
        path = (PREFIX + name).encode() + b'\0'
        require(pos + 24 <= len(data), 'Truncated firmware record')
        n, mode, raw, packed = struct.unpack_from('<IIQQ', data, pos)
        pos += 24
        require((n, mode, raw) == (len(path), 0o644, size) and data.startswith(padded(path), pos),
                'Invalid firmware metadata')
        pos += len(padded(path))
        require(0 < packed <= len(data) - pos, 'Bad firmware length')
        stream = zlib.decompressobj()
        blob = stream.decompress(data[pos:pos+packed], size + 1)
        require(stream.eof and not stream.unused_data and len(blob) == size and
                hashlib.sha256(blob).hexdigest() == PINS[name], 'Wrong firmware readback')
        pos += packed
        require(data[pos:pos+(-packed % 8)] == bytes(-packed % 8), 'Nonzero firmware padding')
        pos += -packed % 8
    require(pos == len(data), 'Unexpected extra firmware records')
