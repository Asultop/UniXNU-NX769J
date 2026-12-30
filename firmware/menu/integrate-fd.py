#!/usr/bin/env python3
"""Replace the embedded NX769J menu application in a 3 MiB UEFI FD."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

FD_BYTES = 3 * 1024 * 1024
MENU_GUID = '9b665204-a133-47a2-9396-9e2b370a4e25'
LOADER_GUID = '1b64af87-8415-4b57-9b16-680d70913b9f'
EXPECTED_ROOT_FILES = 2
EXPECTED_NESTED_FILES = 42
EXPECTED_LOADED_FILES = 40


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def validate_pe(pe):
    if len(pe) < 0x100 or pe[:2] != b'MZ':
        raise ValueError('menu application is not a PE image')
    pe_offset = struct.unpack_from('<I', pe, 0x3c)[0]
    if pe_offset + 24 > len(pe) or pe[pe_offset:pe_offset + 4] != b'PE\0\0':
        raise ValueError('menu application has no PE header')
    machine, sections, timestamp, pointer_symbols, symbols, optional_size, characteristics = struct.unpack_from(
        '<HHIIIHH', pe, pe_offset + 4)
    optional = pe_offset + 24
    if machine != 0xaa64 or optional + optional_size > len(pe):
        raise ValueError('menu application is not an AArch64 PE image')
    if optional_size < 2 or struct.unpack_from('<H', pe, optional)[0] != 0x20b:
        raise ValueError('menu application is not PE32+')
    if sections == 0 or not characteristics & 0x0002:
        raise ValueError('menu application is not executable')


def inventory(bt, firmware):
    outer = bt.fv_files(firmware)[2]
    compressed = bt.compressed_volume(firmware)
    nested = bt.fv_files(compressed[4], 8)[2]
    loaded = sum(item[2][18] in (5, 7, 9) for item in nested)
    if (len(outer) != EXPECTED_ROOT_FILES or len(nested) != EXPECTED_NESTED_FILES or
            loaded != EXPECTED_LOADED_FILES):
        raise ValueError(
            f'unexpected accepted FD inventory: root={len(outer)} nested={len(nested)} loaded={loaded}')
    menus = [item for item in nested if item[1] == MENU_GUID]
    loaders = [item for item in nested if item[1] == LOADER_GUID]
    if len(menus) != 1 or len(loaders) != 1:
        raise ValueError('accepted FD needs one menu application and one DarwinBoot module')
    return {
        'root_files': len(outer),
        'nested_files': len(nested),
        'loaded_files': sum(item[2][18] in (5, 7, 9) for item in nested),
        'menu_guid': MENU_GUID,
        'menu_index': nested.index(menus[0]),
        'menu_fv_bytes': len(menus[0][2]),
        'menu_pe_bytes': len(bt.loader_pe(firmware, MENU_GUID)),
        'loader_guid': LOADER_GUID,
        'loader_index': nested.index(loaders[0]),
        'loader_pe_bytes': len(bt.loader_pe(firmware, LOADER_GUID)),
    }


def integrate(core, base_path, menu_path, output_path, report_path=None, overwrite=False):
    sys.path.insert(0, str(core / 'scripts'))
    from unixnu import boot_template as bt

    base = base_path.read_bytes()
    menu = menu_path.read_bytes()
    if len(base) != FD_BYTES:
        raise ValueError(f'base FD must be {FD_BYTES} bytes, got {len(base)}')
    validate_pe(menu)
    before = inventory(bt, base)
    fd, boundary = bt.replace_loader(base, menu, MENU_GUID)
    after = inventory(bt, fd)
    if len(fd) != FD_BYTES:
        raise ValueError(f'output FD must be {FD_BYTES} bytes, got {len(fd)}')
    if after['nested_files'] != before['nested_files'] or after['root_files'] != before['root_files']:
        raise ValueError('firmware module count changed')
    if bt.loader_pe(fd, MENU_GUID) != menu:
        raise ValueError('menu application did not survive the FD round trip')
    before_nested = bt.fv_files(bt.compressed_volume(base)[4], 8)[2]
    after_nested = bt.fv_files(bt.compressed_volume(fd)[4], 8)[2]
    unrelated_equal = all(
        old[1] == new[1] and (old[1] == MENU_GUID or old[2] == new[2])
        for old, new in zip(before_nested, after_nested)
    )
    if not unrelated_equal or len(before_nested) != len(after_nested):
        raise ValueError('an unrelated firmware module changed')

    report = {
        'schema_version': 1,
        'operation': 'nx769j_menu_fd_integration',
        'base': str(base_path),
        'base_bytes': len(base),
        'base_sha256': sha256(base),
        'menu': str(menu_path),
        'menu_bytes': len(menu),
        'menu_sha256': sha256(menu),
        'output': str(output_path),
        'output_bytes': len(fd),
        'output_sha256': sha256(fd),
        'before': before,
        'after': after,
        'replacement': boundary,
        'unrelated_modules_byte_identical': unrelated_equal,
        'menu_round_trip_exact': True,
    }
    if output_path.exists() and not overwrite:
        raise ValueError(f'output already exists: {output_path}')
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(fd)
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--core', type=Path, required=True, help='UniXNU core checkout')
    parser.add_argument('--base', type=Path, required=True, help='accepted 3 MiB UEFI FD')
    parser.add_argument('--menu', type=Path, required=True, help='current Nx769jPowerOnMenu.efi')
    parser.add_argument('--out', type=Path, required=True, help='integrated 3 MiB UEFI FD')
    parser.add_argument('--report', type=Path, help='optional JSON report')
    parser.add_argument('--overwrite', action='store_true')
    args = parser.parse_args()
    report = integrate(args.core.resolve(), args.base.resolve(), args.menu.resolve(),
                       args.out.resolve(), args.report.resolve() if args.report else None,
                       args.overwrite)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
