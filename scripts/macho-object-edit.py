#!/usr/bin/env python3
"""Apply the two Mach-O object edits needed by late-loaded UniXNU components."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import struct
import tempfile


MH_MAGIC_64 = 0xFEEDFACF
LC_SEGMENT_64 = 0x19
LC_SYMTAB = 0x2
N_EXT = 0x01


def _u32(data: bytearray, offset: int) -> int:
    return struct.unpack_from('<I', data, offset)[0]


def edit_object(data: bytes, section: tuple[str, str], symbol: str) -> bytes:
    result = bytearray(data)
    if len(result) < 32 or _u32(result, 0) != MH_MAGIC_64:
        raise ValueError('input is not a little-endian 64-bit Mach-O object')
    command_count = _u32(result, 16)
    command_offset = 32
    section_hits: list[int] = []
    symtab = None
    for _ in range(command_count):
        if command_offset + 8 > len(result):
            raise ValueError('truncated Mach-O load command')
        command = _u32(result, command_offset)
        size = _u32(result, command_offset + 4)
        if size < 8 or command_offset + size > len(result):
            raise ValueError('invalid Mach-O load command size')
        if command == LC_SEGMENT_64:
            if size < 72:
                raise ValueError('truncated LC_SEGMENT_64')
            section_count = _u32(result, command_offset + 64)
            if 72 + section_count * 80 > size:
                raise ValueError('truncated Mach-O section table')
            for index in range(section_count):
                offset = command_offset + 72 + index * 80
                name = bytes(result[offset:offset + 16]).split(b'\0', 1)[0].decode('ascii')
                segment = bytes(result[offset + 16:offset + 32]).split(b'\0', 1)[0].decode('ascii')
                if (segment, name) == section:
                    section_hits.append(offset)
        elif command == LC_SYMTAB:
            if size < 24:
                raise ValueError('truncated LC_SYMTAB')
            symtab = (_u32(result, command_offset + 8), _u32(result, command_offset + 12),
                      _u32(result, command_offset + 16), _u32(result, command_offset + 20))
        command_offset += size
    if len(section_hits) != 1:
        raise ValueError(f'expected exactly one {section[0]},{section[1]} section, found {len(section_hits)}')
    section_offset = section_hits[0]
    struct.pack_into('<Q', result, section_offset + 32, 0)
    struct.pack_into('<Q', result, section_offset + 40, 0)
    struct.pack_into('<I', result, section_offset + 48, 0)
    struct.pack_into('<I', result, section_offset + 52, 0)
    struct.pack_into('<I', result, section_offset + 56, 0)
    struct.pack_into('<I', result, section_offset + 60, 0)
    struct.pack_into('<I', result, section_offset + 64, 0)
    struct.pack_into('<III', result, section_offset + 68, 0, 0, 0)
    if symtab is None:
        raise ValueError('Mach-O object has no LC_SYMTAB')
    symoff, nsyms, stroff, strsize = symtab
    if symoff + nsyms * 16 > len(result) or stroff + strsize > len(result):
        raise ValueError('Mach-O symbol or string table is out of range')
    symbol_hits = []
    for index in range(nsyms):
        entry = symoff + index * 16
        string_index = _u32(result, entry)
        if string_index >= strsize:
            raise ValueError('Mach-O symbol string index is out of range')
        start = stroff + string_index
        end = result.find(b'\0', start, stroff + strsize)
        if end < 0:
            raise ValueError('unterminated Mach-O symbol name')
        if result[start:end].decode('ascii', 'replace') == symbol:
            symbol_hits.append(entry)
    if len(symbol_hits) != 1:
        raise ValueError(f'expected exactly one Mach-O symbol {symbol}, found {len(symbol_hits)}')
    entry = symbol_hits[0]
    result[entry + 4] |= N_EXT
    return bytes(result)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--empty-section', required=True, metavar='SEGMENT,SECTION')
    parser.add_argument('--globalize-symbol', required=True)
    parser.add_argument('input', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    segment, separator, name = args.empty_section.partition(',')
    if not separator or not segment or not name:
        parser.error('--empty-section must be SEGMENT,SECTION')
    if args.input == args.output or not args.input.is_file():
        parser.error('input and output must be distinct and input must exist')
    edited = edit_object(args.input.read_bytes(), (segment, name), args.globalize_symbol)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=args.output.parent, prefix='.' + args.output.name + '.', delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(edited)
    try:
        os.replace(temporary, args.output)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
