#!/usr/bin/env python3
"""Set the APFS Data role in a packed NX769J DBRDISK1 seed.

The seed builder creates OwnerData as a roleless APFS volume. iOS storage
services expect the writable volume to carry APFS_VOL_ROLE_DATA. This tool
edits every resident APSB copy, validates the original Fletcher-64 checksums,
and writes a new packed seed. It never edits the source file in place.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile

PACKED_MAGIC = b'DBRDISK1'
APFS_MAGIC = b'APSB'
BLOCK_SIZE = 4096
ROLE_OFFSET = 0x3c4
VOLUME_UUID_OFFSET = 0xf0
ROLE_NONE = 0x0000
ROLE_DATA = 1 << 6
MOD = 0xffffffff


def fold(value: int) -> int:
    value = (value & MOD) + (value >> 32)
    value = (value & MOD) + (value >> 32)
    if value >= MOD:
        value -= MOD
    return value


def fletcher64(data: bytes | bytearray | memoryview) -> int:
    """APFS Fletcher-64 with the checksum field excluded."""
    sum1 = 0
    sum2 = 0
    words = len(data) // 4
    for index in range(words):
        at = index * 4
        sum1 += int.from_bytes(data[at:at + 4], 'little')
        sum2 += sum1
        if (index + 1) % 512 == 0:
            sum1 = fold(sum1)
            sum2 = fold(sum2)
    sum1 = fold(sum1)
    sum2 = fold(sum2)
    check1 = MOD - fold(sum1 + sum2)
    check2 = MOD - fold(sum1 + check1)
    return (check2 << 32) | check1


def checksum(block: bytearray) -> int:
    return fletcher64(memoryview(block)[8:])


def packed_pages(blob: bytearray) -> tuple[int, dict[int, tuple[int, bytearray]]]:
    if len(blob) < 32 or blob[:8] != PACKED_MAGIC:
        raise ValueError('input is not a DBRDISK1 packed image')
    version, block_size = struct.unpack_from('<II', blob, 8)
    logical, count = struct.unpack_from('<QQ', blob, 16)
    if version != 1 or block_size != BLOCK_SIZE:
        raise ValueError(f'unsupported packed layout version={version} block={block_size}')
    if not logical or logical % BLOCK_SIZE or logical > (1 << 40):
        raise ValueError('invalid packed logical size')
    if count > 65536 or count > (len(blob) - 32) // 16:
        raise ValueError('packed extent table exceeds the input')
    pages: dict[int, tuple[int, bytearray]] = {}
    cursor = 32 + count * 16
    end = 0
    for index in range(count):
        logical_at, length = struct.unpack_from('<QQ', blob, 32 + index * 16)
        if (not length or logical_at < end or logical_at % BLOCK_SIZE or length % BLOCK_SIZE or
                logical_at > logical or length > logical - logical_at or length > len(blob) - cursor):
            raise ValueError(f'invalid packed extent {index}')
        end = logical_at + length
        for within in range(0, length, BLOCK_SIZE):
            page = bytearray(blob[cursor + within:cursor + within + BLOCK_SIZE])
            if not any(page):
                continue
            page_index = (logical_at + within) // BLOCK_SIZE
            if page_index in pages:
                raise ValueError(f'duplicate resident page {page_index}')
            pages[page_index] = (cursor + within, page)
        cursor += length
    if cursor != len(blob):
        raise ValueError('trailing bytes follow the packed extents')
    return logical, pages


def volume_copies(pages: dict[int, tuple[int, bytearray]], volume_uuid: str) -> list[tuple[int, bytearray]]:
    wanted = bytes.fromhex(volume_uuid.replace('-', ''))
    if len(wanted) != 16:
        raise ValueError('volume UUID must contain 32 hexadecimal digits')
    copies: list[tuple[int, bytearray]] = []
    for page_index, (_, page) in sorted(pages.items()):
        if page[32:36] != APFS_MAGIC:
            continue
        stored = struct.unpack_from('<Q', page, 0)[0]
        actual = checksum(page)
        if stored != actual:
            raise ValueError(f'APSB checksum mismatch at page {page_index}: {stored:#x} != {actual:#x}')
        if bytes(page[VOLUME_UUID_OFFSET:VOLUME_UUID_OFFSET + 16]) == wanted:
            copies.append((page_index, page))
    if not copies:
        raise ValueError(f'no APFS volume superblock carries UUID {volume_uuid}')
    roles = {struct.unpack_from('<H', page, ROLE_OFFSET)[0] for _, page in copies}
    if len(roles) != 1:
        raise ValueError(f'volume copies disagree on APFS role: {sorted(roles)}')
    return copies


def set_role(blob: bytearray, volume_uuid: str) -> dict:
    logical, pages = packed_pages(blob)
    copies = volume_copies(pages, volume_uuid)
    old_role = struct.unpack_from('<H', copies[0][1], ROLE_OFFSET)[0]
    if old_role not in (ROLE_NONE, ROLE_DATA):
        raise ValueError(f'refusing unexpected APFS role {old_role:#x}')
    changed = 0
    for _, page in copies:
        if old_role == ROLE_DATA:
            continue
        struct.pack_into('<H', page, ROLE_OFFSET, ROLE_DATA)
        struct.pack_into('<Q', page, 0, checksum(page))
        changed += 1
    for page_index, (file_offset, page) in pages.items():
        if page[32:36] == APFS_MAGIC:
            if struct.unpack_from('<Q', page, 0)[0] != checksum(page):
                raise ValueError(f'post-edit APSB checksum mismatch at page {page_index}')
            blob[file_offset:file_offset + BLOCK_SIZE] = page
    return {
        'logical_bytes': logical,
        'volume_uuid': volume_uuid.upper(),
        'superblock_copies': len(copies),
        'old_role': old_role,
        'new_role': ROLE_DATA,
        'changed_copies': changed,
    }


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=path.name + '.', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        if path.exists():
            raise FileExistsError(path)
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('source', type=Path, help='original DBRDISK1 seed')
    parser.add_argument('output', type=Path, help='new DBRDISK1 seed; must not exist')
    parser.add_argument('--volume-uuid', required=True,
                        help='OwnerData volume UUID, for example 8B08A137-2902-40D5-8DC1-44B8F570ABB8')
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit(f'{args.output} exists; this tool never overwrites a seed')
    source_sha256 = hashlib.sha256(args.source.read_bytes()).hexdigest()
    blob = bytearray(args.source.read_bytes())
    result = set_role(blob, args.volume_uuid)
    write_atomic(args.output, blob)
    report = {
        'source': str(args.source),
        'source_sha256': source_sha256,
        'source_bytes': len(blob),
        'output': str(args.output),
        'output_sha256': hashlib.sha256(blob).hexdigest(),
        **result,
        'device_verified': False,
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
