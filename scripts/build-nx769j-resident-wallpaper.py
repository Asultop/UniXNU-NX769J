#!/usr/bin/env python3
"""Append the converted 24A446 wallpaper tree to a resident DBRDISK1 seed.

The r190 4 GiB OwnerData seed has no /nx769j-wallpaper. The lock-screen
mount looks for that tree on /private/var. This packer keeps the original
APFS extents and adds an NXWALL1 trailer of unique file contents plus the
100 converted overlay paths extracted from a wallpaper-bearing seed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

MAGIC = b'NXWALL1\0'
PAGE = 4096
MAX_FILES = 128
MAX_BLOBS = 64
MAX_PATH = 240
MAX_TRAILER = 32 << 20


def require(ok, message):
    if not ok:
        raise ValueError(message)


def dbr_end(blob: bytes) -> int:
    require(len(blob) >= 32 and blob[:8] == b'DBRDISK1', 'input is not a DBRDISK1 seed')
    version, page = struct.unpack_from('<II', blob, 8)
    logical, count = struct.unpack_from('<QQ', blob, 16)
    require(version == 1 and page == PAGE and logical == 4 << 30 and 0 < count <= 13,
            'resident seed geometry changed')
    cursor = 32 + count * 16
    previous = 0
    for index in range(count):
        start, size = struct.unpack_from('<QQ', blob, 32 + index * 16)
        require(size and start >= previous and not ((start | size) & (PAGE - 1)) and
                start <= logical and size <= logical - start and size <= len(blob) - cursor,
                f'invalid packed extent {index}')
        cursor += size
        previous = start + size
    require(cursor <= len(blob), 'packed seed is truncated')
    return cursor


def collect(root: Path) -> tuple[list[tuple[str, bytes]], dict[bytes, bytes]]:
    require(root.is_dir(), 'wallpaper directory is missing')
    files = []
    blobs = {}
    for path in sorted(root.rglob('*'), key=lambda p: p.relative_to(root).as_posix()):
        if path.is_dir():
            continue
        require(path.is_file() and not path.is_symlink(), f'unexpected wallpaper node {path}')
        relative = path.relative_to(root).as_posix()
        require(relative and len(relative) <= MAX_PATH and '..' not in relative.split('/'),
                f'unsafe wallpaper path {relative}')
        data = path.read_bytes()
        digest = hashlib.sha256(data).digest()
        blobs.setdefault(digest, data)
        files.append((relative, digest))
    require(len(files) == 100, f'expected 100 converted wallpaper files, got {len(files)}')
    require(len(blobs) == 34, f'expected 34 unique wallpaper blobs, got {len(blobs)}')
    require(any(name.endswith('/main.caml') for name, _ in files), 'wallpaper tree has no main.caml')
    require(any(name.endswith('Background-Light.png') for name, _ in files),
            'wallpaper tree has no Background-Light.png')
    return files, blobs


def pack_trailer(files, blobs) -> bytes:
    require(0 < len(files) <= MAX_FILES and 0 < len(blobs) <= MAX_BLOBS, 'wallpaper inventory overflow')
    body = bytearray(MAGIC + struct.pack('<III', 1, len(files), len(blobs)))
    for digest, data in blobs.items():
        body += digest + struct.pack('<I', len(data)) + data
    for relative, digest in files:
        encoded = relative.encode('ascii')
        body += struct.pack('<H', len(encoded)) + encoded + digest
    require(len(body) <= MAX_TRAILER, 'wallpaper trailer exceeds 32 MiB')
    return bytes(body)


def build(seed: Path, wallpaper: Path, output: Path) -> dict:
    require(not output.exists(), 'output already exists')
    blob = seed.read_bytes()
    end = dbr_end(blob)
    require(end == len(blob), 'source seed already has a trailer')
    files, blobs = collect(wallpaper)
    trailer = pack_trailer(files, blobs)
    packed = blob + trailer
    require(len(packed) <= 128 << 20, 'packed seed exceeds the 128 MiB pin limit')
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(packed)
    report = {
        'seed_sha256': hashlib.sha256(blob).hexdigest(),
        'packed_sha256': hashlib.sha256(packed).hexdigest(),
        'packed_bytes': len(packed),
        'trailer_bytes': len(trailer),
        'files': len(files),
        'unique': len(blobs),
        'unique_bytes': sum(len(data) for data in blobs.values()),
    }
    output.with_suffix('.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', type=Path, required=True)
    parser.add_argument('--wallpaper', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.seed, args.wallpaper, args.output), indent=2))


if __name__ == '__main__':
    main()
