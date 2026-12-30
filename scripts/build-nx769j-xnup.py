#!/usr/bin/env python3
"""Build and verify an NX769J XNUP payload without touching a device.

The format is the NX789J-style payload used by a resident loader:
  header: magic "XNUP", uint32 body_bytes
  entries: 16-byte name, uint32 size, uint32 reserved, data padded to 16 bytes

This script only owns the NX769J 24A446 payload contract.  It does not copy
SM8750 addresses, firmware or boot arguments.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAGIC = 0x50554E58  # little-endian bytes "XNUP"
HEADER = struct.Struct('<II')
ENTRY = struct.Struct('<16sII')
ALIGN = 16
PAGE = 4096
DEFAULT_LIMIT = 95_900_000
NAME = re.compile(r'^[A-Za-z0-9._-]{1,15}$')
REQUIRED = ('loader.efi', 'kernel', 'ramdisk', 'cmdline')


def validate_boot_inputs(members: dict[str, bytes]) -> dict:
    """Validate container ABIs before labelling payload bytes as a candidate."""
    pe = members['loader.efi']
    if len(pe) < 64 or pe[:2] != b'MZ':
        raise ValueError('loader.efi must be an AArch64 EFI PE image')
    at = struct.unpack_from('<I', pe, 60)[0]
    if at > len(pe) - 96 or pe[at:at + 4] != b'PE\0\0':
        raise ValueError('invalid loader.efi PE header')
    machine, sections = struct.unpack_from('<HH', pe, at + 4)
    optional = struct.unpack_from('<H', pe, at + 20)[0]
    if (machine != 0xaa64 or not sections or optional < 112 or
            at + 24 + optional + 40 * sections > len(pe) or
            struct.unpack_from('<H', pe, at + 24)[0] != 0x20b or
            struct.unpack_from('<H', pe, at + 24 + 68)[0] != 10):
        raise ValueError('loader.efi requires PE32+ AArch64 EFI application ABI')
    macho = members['kernel']
    if len(macho) < 32:
        raise ValueError('truncated native kernel')
    magic, cpu, subtype, kind, count, size = struct.unpack_from('<6I', macho)
    if (magic, cpu, kind) != (0xfeedfacf, 0x100000c, 2) or subtype not in (0x80000002, 0xc0000002):
        raise ValueError('kernel must be native MH_EXECUTE arm64e for 24A446')
    if count > size // 8 or size > len(macho) - 32:
        raise ValueError('native kernel load commands exceed file')
    at, executable, entry, segments, fixups_seen = 32, [], None, [], False
    for _ in range(count):
        if at + 8 > 32 + size:
            raise ValueError('truncated native kernel load command')
        command, length = struct.unpack_from('<II', macho, at)
        if length < 8 or length % 8 or length > 32 + size - at:
            raise ValueError('invalid native kernel load command size')
        if command == 0x80000035:
            raise ValueError('kernel contains LC_FILESET_ENTRY')
        if command == 0x19:
            if length < 72:
                raise ValueError('truncated native kernel segment')
            va, span, off, filebytes = struct.unpack_from('<4Q', macho, at + 24)
            maximum, initial, nsects = struct.unpack_from('<3I', macho, at + 56)
            if (filebytes > span or off > len(macho) or filebytes > len(macho) - off or
                    va + span >= 1 << 64 or 72 + nsects * 80 > length or initial & ~maximum):
                raise ValueError('invalid native kernel segment extent')
            if span:
                if len(segments) == 64 or any(va < hi and lo < va + span for lo, hi in segments):
                    raise ValueError('native kernel segments overlap or exceed segment limit')
                segments.append((va, va + span))
            if initial & 4:
                executable.append((va, va + filebytes))
        if command == 0x80000034:
            if fixups_seen or length != 16:
                raise ValueError('invalid chained fixups command')
            fixups_seen = True
            fixoff, fixsize = struct.unpack_from('<II', macho, at + 8)
            if fixoff > len(macho) or fixsize > len(macho) - fixoff:
                raise ValueError('chained fixups exceed native kernel')
        if command == 5:
            if length < 288 or struct.unpack_from('<II', macho, at + 8) != (6, 68):
                raise ValueError('invalid ARM64 LC_UNIXTHREAD')
            if entry is not None:
                raise ValueError('duplicate LC_UNIXTHREAD')
            entry = struct.unpack_from('<Q', macho, at + 272)[0]
        at += length
    if at != 32 + size or entry is None or entry % 4 or not any(lo <= entry < hi for lo, hi in executable):
        raise ValueError('native kernel entry is outside file-backed executable segments')
    ramdisk = members['ramdisk']
    if len(ramdisk) < 4096 or ramdisk[32:36] != b'NXSB':
        raise ValueError('ramdisk requires an APFS container superblock')
    block = struct.unpack_from('<I', ramdisk, 36)[0]
    blocks = struct.unpack_from('<Q', ramdisk, 40)[0]
    if block not in (4096, 16384) or not blocks or blocks * block != len(ramdisk):
        raise ValueError('APFS ramdisk geometry differs from member size')
    return {'loader': 'AArch64 EFI PE32+', 'kernel': 'arm64e MH_EXECUTE',
            'entry': hex(entry), 'ramdisk': 'APFS NXSB', 'runtime_qualified': False}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def align(value: int, boundary: int = ALIGN) -> int:
    return (value + boundary - 1) & ~(boundary - 1)


def pack(entries: list[tuple[str, bytes]]) -> bytes:
    if not entries:
        raise ValueError('XNUP needs at least one entry')
    if len(entries) > 32:
        raise ValueError('XNUP exceeds 32 directory entries')
    seen = set()
    body = bytearray()
    for name, data in entries:
        if not NAME.fullmatch(name):
            raise ValueError(f'invalid XNUP member name: {name!r}')
        if name in seen:
            raise ValueError(f'duplicate XNUP member: {name}')
        seen.add(name)
        raw_name = name.encode('ascii') + b'\0'
        if len(raw_name) > 16:
            raise ValueError(f'XNUP member name too long: {name}')
        if len(data) > 0xFFFFFFFF:
            raise ValueError(f'XNUP member too large: {name}')
        body += ENTRY.pack(raw_name.ljust(16, b'\0'), len(data), 0)
        body += data
        body += b'\0' * (-len(data) % ALIGN)
    if len(body) > 0xFFFFFFFF:
        raise ValueError('XNUP body exceeds uint32 size')
    return HEADER.pack(MAGIC, len(body)) + bytes(body)


def parse(blob: bytes) -> dict:
    if len(blob) < HEADER.size:
        raise ValueError('truncated XNUP header')
    magic, size = HEADER.unpack_from(blob)
    if magic != MAGIC:
        raise ValueError(f'bad XNUP magic: {magic:#x}')
    if size != len(blob) - HEADER.size:
        raise ValueError(f'XNUP size mismatch: header={size}, actual={len(blob) - HEADER.size}')
    end = HEADER.size + size
    pos = HEADER.size
    entries = []
    seen = set()
    while pos < end:
        if pos + ENTRY.size > end:
            raise ValueError(f'truncated XNUP entry at {pos:#x}')
        raw_name, length, reserved = ENTRY.unpack_from(blob, pos)
        if raw_name[0] == 0:
            if any(blob[pos:end]):
                raise ValueError('non-zero bytes after XNUP terminator')
            pos = end
            break
        if len(entries) == 32:
            raise ValueError('XNUP exceeds 32 directory entries')
        nul = raw_name.find(b'\0')
        if nul < 0:
            raise ValueError(f'XNUP member name is not terminated at {pos:#x}')
        if any(raw_name[nul:]):
            raise ValueError('non-zero XNUP member name padding')
        try:
            name = raw_name[:nul].decode('ascii')
        except UnicodeDecodeError as error:
            raise ValueError(f'non-ASCII XNUP member name at {pos:#x}') from error
        if not NAME.fullmatch(name) or name in seen:
            raise ValueError(f'invalid or duplicate XNUP member: {name!r}')
        if reserved != 0:
            raise ValueError(f'non-zero XNUP reserved field for {name}')
        seen.add(name)
        data_at = pos + ENTRY.size
        data_end = data_at + length
        padded_data = align(length)
        padded_end = pos + ENTRY.size + padded_data
        if data_end > end or padded_end > end:
            raise ValueError(f'XNUP member exceeds payload: {name}')
        padding = blob[data_end:data_end + (padded_data - length)]
        if any(padding):
            raise ValueError(f'non-zero XNUP padding for {name}')
        entries.append({'name': name, 'size': length, 'offset': data_at,
                        'padded_size': padded_end - pos,
                        'sha256': sha256(blob[data_at:data_end])})
        pos = padded_end
    if pos != end:
        raise ValueError('XNUP entry alignment does not end at payload boundary')
    if not entries:
        raise ValueError('XNUP has no entries')
    return {'magic': MAGIC, 'body_bytes': size, 'bytes': len(blob), 'entries': entries}


def _vendor_boot_module():
    for directory in (ROOT / 'out/ios27/core/scripts', Path('/home/alivn/unixnu/UniXNU/scripts')):
        if (directory / 'unixnu/vendor_boot.py').is_file():
            sys.path.insert(0, str(directory))
            from unixnu import vendor_boot
            return vendor_boot
    raise RuntimeError('UniXNU vendor_boot module not found; payload-only build remains available')


def _align(value: int) -> int:
    return (value + PAGE - 1) & ~(PAGE - 1)


def _vendor_capacity(parts: dict) -> int:
    def used(ramdisk: int) -> int:
        dtb_start = _align(PAGE + ramdisk)
        table_start = _align(dtb_start + len(parts['dtb']))
        bootconfig_start = _align(table_start + len(parts['table']))
        vbmeta_start = _align(bootconfig_start + len(parts['bootconfig']))
        return vbmeta_start + len(parts['vbmeta']) + 64
    low, high = 0, parts['partition_bytes']
    while low < high:
        middle = (low + high + 1) // 2
        if used(middle) <= parts['partition_bytes']:
            low = middle
        else:
            high = middle - 1
    return low


def _write_atomic(path: Path, data: bytes, overwrite: bool) -> None:
    if path.exists() and not overwrite:
        raise ValueError(f'output exists: {path}')
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f'.{path.name}.', delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(data)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def build(args) -> dict:
    if args.device != 'NX769J':
        raise ValueError('this builder is board-private to NX769J')
    board = None
    board_config = getattr(args, 'board_config', None)
    if board_config:
        board_path = Path(board_config)
        if not board_path.is_file():
            raise ValueError(f'missing board config: {board_path}')
        board = tomllib.loads(board_path.read_text(encoding='utf-8'))
        if board.get('device') != 'NX769J' or board.get('schema') != 1:
            raise ValueError('board config is not NX769J schema 1')
        if (board.get('os'), board.get('darwin'), board.get('xnu'), board.get('identity')) != (
                'ios-27.0.1-24A446', '25.5.0', '12377.121.6', 'iPhone17,2/D94AP'):
            raise ValueError('board config target differs from NX769J 24A446')
        if args.limit > int(board['carrier']['payload_limit_bytes']):
            raise ValueError('payload limit exceeds the board carrier limit')
    inputs = [('loader.efi', args.loader), ('kernel', args.kernel), ('ramdisk', args.ramdisk)]
    for name, path in inputs:
        if not path.is_file():
            raise ValueError(f'missing {name}: {path}')
    entries = [(name, path.read_bytes()) for name, path in inputs]
    for item in args.member:
        if '=' not in item:
            raise ValueError('--member must be NAME=PATH')
        name, raw_path = item.split('=', 1)
        path = Path(raw_path)
        if not path.is_file():
            raise ValueError(f'missing member {name}: {path}')
        entries.append((name, path.read_bytes()))
    if any(c in args.cmdline for c in ('\0', '\n', '\r')):
        raise ValueError('cmdline must be one line without NUL')
    if len(args.cmdline.encode('utf-8')) >= 1024:
        raise ValueError('cmdline exceeds the XNU 12377 boot_args ABI')
    entries.append(('cmdline', args.cmdline.encode('utf-8') + b'\0'))
    entries.sort(key=lambda item: (item[0] not in REQUIRED, item[0]))
    if len({name for name, _ in entries}) != len(entries):
        raise ValueError('duplicate member name')
    blob = pack(entries)
    parsed = parse(blob)
    by_name = {entry['name']: entry for entry in parsed['entries']}
    raw_by_name = dict(entries)
    validation = None
    if getattr(args, 'role', 'host-format-fixture') == 'boot-candidate':
        validation = validate_boot_inputs(raw_by_name)
    for entry in parsed['entries']:
        if blob[entry['offset']:entry['offset'] + entry['size']] != raw_by_name[entry['name']]:
            raise ValueError(f'XNUP parse round-trip failed: {entry["name"]}')
    if set(REQUIRED) - set(by_name):
        raise ValueError(f'missing required XNUP entries: {sorted(set(REQUIRED) - set(by_name))}')
    for name, data in entries:
        if sha256(data) != by_name[name]['sha256']:
            raise ValueError(f'XNUP member hash mismatch: {name}')
    if len(blob) > args.limit:
        raise ValueError(f'XNUP payload {len(blob)} exceeds limit {args.limit}')
    report = {
        'schema': 1,
        'device': 'NX769J',
        'target': {'os': 'ios-27.0.1-24A446', 'darwin': '25.5.0', 'xnu': '12377.121.6',
                   'identity': 'iPhone17,2/D94AP'},
        'profile': args.profile,
        'artifact_role': getattr(args, 'role', 'host-format-fixture'),
        'input_validation': validation,
        'board_config_sha256': sha256(Path(board_config).read_bytes()) if board_config else None,
        'payload': {'sha256': sha256(blob), 'bytes': len(blob), 'body_bytes': parsed['body_bytes']},
        'entries': parsed['entries'],
        'cmdline': args.cmdline,
        'limits': {'payload_limit': args.limit},
    }
    if args.vendor_boot_stock:
        vendor_boot = _vendor_boot_module()
        stock = args.vendor_boot_stock.read_bytes()
        if board:
            if sha256(stock) != board['carrier']['stock_vendor_boot_sha256']:
                raise ValueError('stock vendor_boot hash differs from board config')
            if len(stock) != int(board['carrier']['partition_bytes']):
                raise ValueError('stock vendor_boot size differs from board config')
        parts = vendor_boot.parse(stock)
        capacity = _vendor_capacity(parts)
        if len(blob) > capacity:
            raise ValueError(f'XNUP payload {len(blob)} exceeds vendor_boot ramdisk capacity {capacity}')
        if args.vendor_boot_out:
            if args.vendor_boot_out.exists() and not args.overwrite:
                raise ValueError(f'vendor_boot output exists: {args.vendor_boot_out}')
            vendor_boot.build(args.vendor_boot_stock, blob, output=args.vendor_boot_out,
                              verify_against=True)
            image = args.vendor_boot_out.read_bytes()
            rebuilt = vendor_boot.parse(image)
            if rebuilt['ramdisk'] != blob or rebuilt['dtb'] != parts['dtb'] or \
               rebuilt['bootconfig'] != parts['bootconfig'] or rebuilt['vbmeta'] != parts['vbmeta']:
                raise ValueError('vendor_boot round-trip changed non-ramdisk data')
            report['vendor_boot'] = {
                'stock_sha256': sha256(stock), 'image_sha256': sha256(image),
                'image_bytes': len(image), 'ramdisk_bytes': len(blob),
                'avb_policy': 'preserved stock vbmeta; modified ramdisk authentication unverified',
                'ramdisk_capacity': capacity,
                'layout': {'table_count': rebuilt['table_count'], 'table_entry': rebuilt['table_entry'],
                           'ramdisk_address': rebuilt['ramdisk_address']}}
    return blob, report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--loader', type=Path, required=True)
    parser.add_argument('--kernel', type=Path, required=True)
    parser.add_argument('--ramdisk', type=Path, required=True)
    parser.add_argument('--cmdline', default='')
    parser.add_argument('--member', action='append', default=[], metavar='NAME=PATH')
    parser.add_argument('--device', default='NX769J')
    parser.add_argument('--profile', choices=('full', 'power', 'ufs', 'display', 'touch', 'gpu',
                                               'wifi', 'baseband', 'all'), default='full')
    parser.add_argument('--role', choices=('host-format-fixture', 'boot-candidate'),
                        default='host-format-fixture')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--limit', type=int, default=DEFAULT_LIMIT)
    parser.add_argument('--board-config', type=Path, default=ROOT / 'scripts/data/nx769j-xnup.toml')
    parser.add_argument('--vendor-boot-stock', type=Path)
    parser.add_argument('--vendor-boot-out', type=Path)
    parser.add_argument('--overwrite', action='store_true')
    args = parser.parse_args()
    try:
        if args.vendor_boot_out and not args.vendor_boot_stock:
            raise ValueError('--vendor-boot-out requires --vendor-boot-stock')
        outputs = [args.output, args.manifest]
        if args.vendor_boot_out:
            outputs.extend([args.vendor_boot_out, args.vendor_boot_out.parent / 'vendor_boot.json'])
        inputs = [args.loader, args.kernel, args.ramdisk, args.board_config]
        if args.vendor_boot_stock:
            inputs.append(args.vendor_boot_stock)
        inputs.extend(Path(item.split('=', 1)[1]) for item in args.member if '=' in item)
        resolved = [path.resolve() for path in outputs]
        if len(set(resolved)) != len(resolved) or set(resolved) & {path.resolve() for path in inputs}:
            raise ValueError('output paths must be distinct and must preserve input files')
        for path in outputs:
            if path.exists() and not args.overwrite:
                raise ValueError(f'output exists: {path}')
        blob, report = build(args)
        _write_atomic(args.output, blob, args.overwrite)
        _write_atomic(args.manifest, (json.dumps(report, indent=2, sort_keys=True) + '\n').encode(), args.overwrite)
        print(f'XNUP {args.output} bytes={len(blob)} sha256={report["payload"]["sha256"]}')
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
