#!/usr/bin/env python3
"""Mark an arm64e Mach-O executable with the kernel pointer-authentication ABI subtype."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import struct
import tempfile

MH_MAGIC_64 = 0xFEEDFACF
CPU_TYPE_ARM64 = 0x0100000C
CPU_SUBTYPE_ARM64E = 0x80000002
CPU_SUBTYPE_ARM64E_KERNEL = 0xC0000002
MH_EXECUTE = 2


def patch(data: bytes) -> bytes:
    if len(data) < 32:
        raise ValueError('input is not an arm64e MH_EXECUTE Mach-O')
    magic, cpu, subtype, filetype = struct.unpack_from('<4I', data)
    if (magic, cpu, filetype) != (MH_MAGIC_64, CPU_TYPE_ARM64, MH_EXECUTE) or subtype not in (
            CPU_SUBTYPE_ARM64E, CPU_SUBTYPE_ARM64E_KERNEL):
        raise ValueError('input is not an arm64e MH_EXECUTE Mach-O')
    result = bytearray(data)
    struct.pack_into('<I', result, 8, CPU_SUBTYPE_ARM64E_KERNEL)
    return bytes(result)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path)
    args = parser.parse_args()
    if not args.path.is_file():
        parser.error('path must be an existing file')
    data = args.path.read_bytes()
    if struct.unpack_from('<I', data, 8)[0] == CPU_SUBTYPE_ARM64E_KERNEL:
        return
    patched = patch(data)
    with tempfile.NamedTemporaryFile(dir=args.path.parent, prefix='.' + args.path.name + '.', delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(patched)
    try:
        os.replace(temporary, args.path)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
