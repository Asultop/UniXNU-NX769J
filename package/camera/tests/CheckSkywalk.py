#!/usr/bin/env python3
"""Compile the D94AP Skywalk packet layout in a private Clang overlay."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import tempfile
from collections import Counter

from unicorn import Uc, UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM
from unicorn.arm64_const import UC_ARM64_REG_SP, UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_LR
from unicorn.arm64_const import UC_ARM64_REG_PC, UC_CPU_ARM64_MAX

HERE = Path(__file__).resolve().parent
INPUTS = ('bsd/skywalk/packet/packet_var.h', 'bsd/skywalk/packet/packet_kern.c',
          'bsd/net/kpi_interface.c')
KC = 'fa07057bf34f33af1ec26681ad0c87c13e5aaa548a300740eddb0e92876e5f95'
FPD = {
    '_kern_packet_set_fpd_sequence_number': 0xfffffff00b2400dc,
    '_kern_packet_set_fpd_context_id': 0xfffffff00b2400f8,
    '_kern_packet_set_fpd_command': 0xfffffff00b240118,
}
XFLAG = '_nx769j_ifnet_set_xflag29'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def compile_overlay(tree, dest):
    source = tree / '.cache/xnu-work'
    recipes = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT'
    roots = []
    with tempfile.TemporaryDirectory(prefix='nx-skywalk-') as folder:
        stage = Path(folder)
        for path in INPUTS:
            local = stage / path
            local.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / path, local)
            roots.append({'type': 'file', 'name': str(source / path), 'external-contents': str(local)})
        subprocess.run(['git', 'apply', HERE / 'Skywalk.patch'], cwd=stage, check=True,
                       env={**os.environ, 'GIT_CEILING_DIRECTORIES': str(stage.parent)})
        overlay = stage / 'overlay.json'
        overlay.write_text(json.dumps({'version': 0, 'roots': roots}))
        for path in INPUTS[1:]:
            obj = Path(path).stem + '.o'
            recipe = json.loads((recipes / (obj + '.json')).read_text().strip().rstrip(','))
            args = recipe['arguments']
            require(recipe['file'] == str(source / path) and args.count(recipe['file']) == 1 and
                    '-c' in args and args.count('-o') == 1 and args[args.index('-o') + 1] == obj and
                    not any(a.startswith(('-M', '-serialize', '--serialize')) for a in args),
                    f'Unexpected recipe for {obj}')
            counts = []
            for name in ('baseline-' + obj, obj):
                args[args.index('-o') + 1] = str(stage / name)
                if name == obj:
                    args.extend(['-ivfsoverlay', str(overlay)])
                result = subprocess.run(args, cwd=recipe['directory'], capture_output=True, text=True)
                (dest / (name + '.log')).write_text(result.stderr)
                require(result.returncode == 0, result.stderr[-1400:])
                counts.append(Counter(re.findall(r'warning: (.*)', result.stderr)))
                shutil.copyfile(stage / name, dest / name)
            require(not counts[1] - counts[0], f'Additional warnings for {obj}: {counts[1] - counts[0]}')
            print(obj, 'baseline and overlay diagnostics', *(sum(c.values()) for c in counts))


def object_text(path):
    data = path.read_bytes()
    require(struct.unpack_from('<4I', data) == (0xfeedfacf, 0x100000c, 0x80000002, 1) or
            struct.unpack_from('<4I', data) == (0xfeedfacf, 0x100000c, 2, 1), 'Expected arm64e object')
    pos = 32
    text = None
    target = None
    for _ in range(struct.unpack_from('<I', data, 16)[0]):
        kind, size = struct.unpack_from('<II', data, pos)
        if kind == 0x19:
            for at in range(pos + 72, pos + size, 80):
                if data[at:at+16].rstrip(b'\0') == b'__text':
                    addr, length, off = struct.unpack_from('<QQI', data, at + 32)
                    require(not addr and off + length <= len(data), 'Unexpected text offset')
                    text = data[off:off + length]
        if kind == 0x32:
            target = struct.unpack_from('<II', data, pos + 8)
        pos += size
    require(text and target == (2, 27 << 16), 'Missing iOS 27.0 text')
    symbols = {}
    for line in subprocess.check_output(['llvm-nm', path], text=True).splitlines():
        cols = line.split()
        if len(cols) == 3 and cols[1] in ('T', 't'):
            symbols[cols[2]] = int(cols[0], 16)
    return text, symbols


def cpu_with(text):
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    cpu.ctl_set_cpu_model(UC_CPU_ARM64_MAX)
    cpu.mem_map(0x10000, 0x4000)
    cpu.mem_write(0x10000, text)
    cpu.mem_map(0x20000, 0x2000)
    return cpu


def packet_cases(stock, packet, symbols):
    entries = list(FPD)
    old = cpu_with(stock.read(FPD[entries[0]], 108))
    start = symbols[entries[0]]
    new = cpu_with(packet[start:start + 128])
    count = 0
    for name, values in zip(entries, ((0, 1, 0x80000000, 0xffffffff),
                                     (*range(128), 0x8000, 0xffff), range(256))):
        for flags in (0, 1, 0x03fe, 0x7000, 0x8000, 0xffff):
            initial = bytearray((n * 43 + 17) & 255 for n in range(256))
            struct.pack_into('<H', initial, 0xd4, flags)
            for value in values:
                outcomes = []
                for cpu, pc in ((old, FPD[name] - FPD[entries[0]]), (new, symbols[name] - start)):
                    cpu.mem_write(0x20000, bytes(initial))
                    cpu.reg_write(UC_ARM64_REG_X0, 0x20000)
                    cpu.reg_write(UC_ARM64_REG_X1, value)
                    cpu.reg_write(UC_ARM64_REG_LR, 0x11000)
                    cpu.emu_start(0x10000 + pc, 0x11000, count=20)
                    require(cpu.reg_read(UC_ARM64_REG_PC) == 0x11000, 'Setter did not return')
                    outcomes.append((cpu.reg_read(UC_ARM64_REG_X0), cpu.mem_read(0x20000, 256)))
                require(outcomes[0] == outcomes[1], f'{name} disagrees for {value}/{flags}')
                status, after = outcomes[1]
                require(after[:0xd0] == initial[:0xd0] and after[0xd6:] == initial[0xd6:],
                        'Adjacent packet state changed')
                if name == entries[2] and value > 7:
                    require(status == 22 and after == initial, 'Invalid command modified packet')
                count += 1
    return count


def interface_cases(stock, native, interface, offset, obj):
    # The open kernel uses if_inp +0x500, if_xflags +0xd4. The donor uses
    # +0x600 and +0xd8. Check both guards and the actual native atomic helper.
    names = {name: a for a, group in native.symbols().items() for name in group}
    setter = names['_if_set_xflags']
    atomic = names['_OSBitOrAtomic']
    dis = subprocess.check_output(['llvm-objdump', '--macho', '-d', obj], text=True)
    func = dis.split(XFLAG + ':', 1)[1].split('\n_', 1)[0]
    require('b\t_if_set_xflags' in func and func.count('bl\t_assfail') == 3, 'Unexpected helper calls')
    require(atomic > setter and atomic - setter < 1 << 27, 'Out-of-range atomic call')
    require(struct.unpack('<I', native.read(setter + 12, 4))[0] ==
            0x14000000 | ((atomic - setter - 12) >> 2), 'Changed atomic helper')
    count = 0
    for original in (True, False):
        text = stock.read(0xfffffff00ae7bec8, 124) if original else interface[offset:offset+132]
        cpu = cpu_with(text)
        if not original:
            # Resolve the object's tail call to the native implementation.
            cpu.mem_write(0x10100, native.read(setter, 12))
            cpu.mem_write(0x1010c, native.read(atomic, 8))
        def stop(vm, pc, size, context):
            if pc >= 0x10000 + (0x30 if original else 0x3c):
                vm.emu_stop()
        cpu.hook_add(UC_HOOK_CODE, stop, begin=0x10000, end=0x100ff)
        for guard in range(4):
            for bits in (0, 0x10000000, 0xcff7ff33, 0xffffffff):
                obj_data = bytearray(0x680)
                field = 0xd8 if original else 0xd4
                struct.pack_into('<I', obj_data, field, bits)
                struct.pack_into('<Q', obj_data, 0x600 if original else 0x500, guard == 2)
                obj_data[0x78] = int(guard != 3)
                cpu.mem_write(0x20000, bytes(obj_data))
                cpu.reg_write(UC_ARM64_REG_SP, 0x22000)
                cpu.reg_write(UC_ARM64_REG_X0, 0 if guard == 1 else 0x20000)
                cpu.reg_write(UC_ARM64_REG_LR, 0x11000)
                cpu.emu_start(0x10000, 0x11000, count=30)
                expected = (0x30, 0x34, 0x4c, 0x64) if original else (0x38, 0x3c, 0x54, 0x6c)
                require(cpu.reg_read(UC_ARM64_REG_PC) == 0x10000 + expected[guard], 'Wrong ifnet guard')
                if not guard:
                    if not original:
                        cpu.emu_start(0x10100, 0x11000, count=6)
                        require(cpu.reg_read(UC_ARM64_REG_PC) == 0x11000, 'Atomic helper did not return')
                    struct.pack_into('<I', obj_data, field, bits | 0x20000000)
                require(cpu.mem_read(0x20000, len(obj_data)) == obj_data, 'Wrong ifnet field or bits')
                count += 1
    return count


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    tree, out = args.tree.resolve(), args.out.resolve()
    require(not out.is_relative_to(tree), 'Keep the experiment outside the shared tree')
    out.mkdir(parents=True, exist_ok=True)
    compile_overlay(tree, out)
    packet, symbols = object_text(out / 'packet_kern.o')
    interface, if_symbols = object_text(out / 'kpi_interface.o')
    report = json.loads((tree.parent / 'kernel/kernel.json').read_bytes())
    donor = Path(report['kernelcache']).read_bytes()
    require(hashlib.sha256(donor).hexdigest() == KC, 'Unexpected D94AP input')
    Image = runpy.run_path(str(tree / 'kits/XnuPrelink/kc_image.py'))['Image']
    stock = Image(donor, Image(donor).entries['com.apple.kernel'][1])
    print('FPD comparisons', packet_cases(stock, packet, symbols))
    native = Image(Path(report['native']).read_bytes())
    print('ifnet paths', interface_cases(stock, native, interface, if_symbols[XFLAG], out / 'kpi_interface.o'))
