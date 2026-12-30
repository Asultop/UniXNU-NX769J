#!/usr/bin/env python3
"""Compile, prelink and package one externalized NX769J driver-pack module."""
import argparse
import hashlib
import json
import os
import runpy
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S_ZEROFILL = 0x1


def macho_symbols(path: Path) -> dict[str, list[int]]:
    data = path.read_bytes()
    magic, cpu, subtype, filetype, ncmds, sizeofcmds, flags, reserved = struct.unpack_from('<IiiIIIII', data)
    if magic != 0xfeedfacf:
        raise ValueError('kernel is not a 64-bit Mach-O')
    offset = 32
    symtab = None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', data, offset)
        if cmd == 0x2:
            symtab = struct.unpack_from('<4I', data, offset + 8)
        offset += size
    if not symtab:
        raise ValueError('kernel has no symbol table')
    symoff, nsyms, stroff, strsize = symtab
    strings = data[stroff:stroff + strsize]
    symbols: dict[str, list[int]] = {}
    for i in range(nsyms):
        strx, kind, sect, desc, value = struct.unpack_from('<IBBHQ', data, symoff + i * 16)
        if kind & 0xe0 or kind & 0x0e != 0x0e:
            continue
        end = strings.find(b'\0', strx)
        name = strings[strx:end].decode('ascii', 'replace')
        symbols.setdefault(name, []).append(value)
    return symbols


def undefined_symbols(path: Path) -> list[str]:
    data = path.read_bytes()
    magic, cpu, subtype, filetype, ncmds, sizeofcmds, flags, reserved = struct.unpack_from('<IiiIIIII', data)
    if magic != 0xfeedfacf:
        raise ValueError('module object is not a 64-bit Mach-O')
    offset = 32
    symtab = None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', data, offset)
        if cmd == 0x2:
            symtab = struct.unpack_from('<4I', data, offset + 8)
        offset += size
    if not symtab:
        raise ValueError('module object has no symbol table')
    symoff, nsyms, stroff, strsize = symtab
    strings = data[stroff:stroff + strsize]
    names = []
    for i in range(nsyms):
        strx, kind, sect, desc, value = struct.unpack_from('<IBBHQ', data, symoff + i * 16)
        if kind & 0xe0 or kind & 0x0e != 0x00:
            continue
        end = strings.find(b'\0', strx)
        name = strings[strx:end].decode('ascii', 'replace')
        if name and name not in names:
            names.append(name)
    return names


def find_module(manifest: Path, name: str) -> dict:
    data = json.loads(manifest.read_text(encoding='utf-8'))
    rows = [row for row in data['modules'] if row['name'] == name]
    if len(rows) != 1:
        raise ValueError('unknown or duplicate module: ' + name)
    row = rows[0]
    if not row.get('externalized') or not row.get('pack_slot'):
        raise ValueError('module is not externalized: ' + name)
    return row


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--module', required=True)
    ap.add_argument('--kernel', type=Path, required=True)
    ap.add_argument('--tree', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--manifest', type=Path, default=ROOT / 'package/drivers/modules.json')
    ap.add_argument('--clang', default='clang')
    ap.add_argument('--ld', default='/opt/unixnu-linux/CommandLineTools/usr/bin/ld')
    ap.add_argument('--report', type=Path)
    a = ap.parse_args()
    row = find_module(a.manifest, a.module)
    slot = row['pack_slot']
    source = ROOT / row['native_adapter']['source']
    if not source.is_file():
        raise ValueError('module source is missing: ' + str(source))
    kernel_symbols = macho_symbols(a.kernel)
    for symbol in ('_nx769j_pack_text_slot', '_nx769j_pack_data_slot'):
        if len(kernel_symbols.get(symbol, [])) != 1:
            raise ValueError('kernel lacks a unique ' + symbol)
    text_va = kernel_symbols['_nx769j_pack_text_slot'][0] + slot['text_offset']
    data_va = kernel_symbols['_nx769j_pack_data_slot'][0] + slot['data_offset']
    a.out.mkdir(parents=True, exist_ok=True)
    obj = a.out / (a.module + '-pack.o')
    reserve_obj = a.out / 'Nx769jPackReserve.o'
    syms = a.out / 'syms.s'
    module = a.out / (a.module + '-module.macho')
    image = a.out / (a.module + '-image.bin')
    report_path = a.report or (a.out / (a.module + '-image.json'))
    tree = a.tree.resolve()
    sys.path.insert(0, str(tree / 'scripts'))
    compiler = runpy.run_path(str(ROOT / 'scripts/build-nx769j-battery.py'))['compile_command']
    relative = ('iokit/DEVELOPMENT/IOPlatformExpert.cpo.json' if source.suffix in ('.cpp', '.mm')
                else 'osfmk/DEVELOPMENT/startup.o.json')
    recipe = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837' / relative
    record = json.loads(recipe.read_text().strip().rstrip(','))
    command = compiler(record, obj, source, tree)
    # Pack modules run in the already validated kernel; keep the exact XNU
    # ABI and warning flags without duplicating sanitizer/stack instrumentation.
    command = [value for value in command
               if not (value == '-fsanitize-minimal-runtime' or value.startswith('-fsanitize=') or
                       value.startswith('-fsanitize-ignorelist'))]
    command += ['-fno-stack-protector', '-I', str(ROOT / 'package/drivers'),
                '-mgeneral-regs-only', '-mstrict-align', '-DNX769J_PACK_MODULE',
                '-DNX769J_RESIDENT_IO=1']
    if a.module == 'gpu':
        orderly = os.environ.get('NX769J_ORDERLY_EDL', '0')
        if orderly not in ('0', '1') or (orderly == '1') != ('_nx769j_native_driver_final_stop' in kernel_symbols):
            raise ValueError('GPU pack must match the final-stop lifecycle in the linked kernel')
        if orderly == '1':
            command.append('-DNX769J_ORDERLY_EDL=1')
    if source.suffix in ('.cpp', '.mm'):
        command.append('-Wno-missing-field-initializers')
    subprocess.run(command, cwd=record['directory'], check=True)
    reserve_command = [a.clang, '--target=arm64e-apple-ios27.0', '-std=c11', '-O2',
                       '-ffreestanding', '-mkernel', '-fno-stack-protector',
                       '-mgeneral-regs-only', '-mstrict-align',
                       '-fptrauth-function-pointer-type-discrimination',
                       '-Wall', '-Wextra', '-Werror', '-I', str(ROOT / 'package/drivers'),
                       '-c', str(ROOT / 'package/drivers/Nx769jPackReserve.c'),
                       '-o', str(reserve_obj)]
    subprocess.run(reserve_command, check=True)
    lines = []
    resolved = {}
    for symbol in undefined_symbols(obj):
        values = kernel_symbols.get(symbol, [])
        if len(values) != 1:
            raise ValueError('unresolved or ambiguous pack symbol: ' + symbol)
        resolved[symbol] = values[0]
        lines.append(f'.globl {symbol}')
        lines.append(f'.set {symbol}, 0x{values[0]:x}')
    syms.write_text('\n'.join(lines) + '\n', encoding='ascii')
    syms_obj = a.out / 'syms.o'
    syms_command = [a.clang, '--target=arm64e-apple-ios27.0', '-c', str(syms), '-o', str(syms_obj)]
    subprocess.run(syms_command, check=True)
    advance = '_nx769j_pack_' + a.module + '_advance'
    quiesce = '_nx769j_pack_' + a.module + '_quiesce'
    link = [a.ld, '-arch', 'arm64e', '-static', '-pagezero_size', '0x0', '-e', advance,
            '-segaddr', '__TEXT', '0x0', '-segaddr', '__TEXT_EXEC', hex(text_va),
            '-segaddr', '__DATA', hex(data_va),
            '-rename_section', '__TEXT', '__text', '__TEXT_EXEC', '__pack_text',
            '-rename_section', '__TEXT', '__cstring', '__TEXT_EXEC', '__pack_cstring',
            '-rename_section', '__TEXT', '__const', '__DATA', '__const',
            '-rename_section', '__DATA', '__bss', '__DATA', '__pack_bss',
            str(reserve_obj), str(obj), str(syms_obj), '-o', str(module)]
    subprocess.run(link, check=True)
    package = [sys.executable, str(ROOT / 'scripts/build-nx769j-pack-image.py'),
               '--module', str(module), '--out', str(image),
               '--advance-symbol', advance, '--quiesce-symbol', quiesce,
               '--report', str(report_path)]
    subprocess.run(package, check=True)
    sys.path.insert(0, str(ROOT / 'scripts'))
    from nx769j_driver_pack import parse_image
    parsed = parse_image(image.read_bytes())
    if parsed['text_va'] != text_va or parsed['data_va'] != data_va:
        raise ValueError('pack image VAs do not match the reserved slot')
    if parsed['text_bytes'] > slot['text_bytes']:
        raise ValueError('pack image text exceeds its slot')
    if parsed['data_bytes'] + parsed['bss_bytes'] > slot['data_bytes']:
        raise ValueError('pack image data/BSS exceeds its slot')
    report = json.loads(report_path.read_text())
    report.update({'module': a.module, 'source': str(source), 'slot': slot,
                   'resolved_symbols': resolved, 'commands': [command, reserve_command, syms_command, link, package]})
    report_path.write_text(json.dumps(report, indent=2) + '\n')
    print(f"{a.module}: image={image} bytes={len(image.read_bytes())} "
          f"text={parsed['text_bytes']}/{slot['text_bytes']} "
          f"data+bss={parsed['data_bytes'] + parsed['bss_bytes']}/{slot['data_bytes']}")


if __name__ == '__main__':
    main()
