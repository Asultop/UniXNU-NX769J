#!/usr/bin/env python3
"""Exercise the packed normal entry and detached Linux trampoline on QEMU virt."""
import argparse
import os
import re
from pathlib import Path
import struct
import subprocess
import tempfile
import time
import zlib

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'firmware/Platforms/ZTE/nx769jPkg'
BASE, INFO, SHIM, FAT = 0xa8000000, 0x2800000, 0x2820000, 0x2b21000


def check(args, folder):
    suffix = '.exe' if os.name == 'nt' else ''
    def assemble(name, address, flag, *extra):
        elf = folder / (name + '.elf')
        raw = folder / (name + '.bin')
        subprocess.run([args.llvm_bin / ('clang'+suffix), '--target=aarch64-none-elf', '-nostdlib',
                        '-Wl,-Ttext,'+hex(address), '-Wl,-e,_start', '-I', PKG/'Include', '-D'+flag,
                        ROOT/'firmware/power-on/diagnostic.S', *extra, '-o', elf], check=True)
        subprocess.run([args.llvm_bin / ('llvm-objcopy'+suffix), '-j', '.text', '-O', 'binary', elf, raw], check=True)
        return raw
    def abl_image(name, *defines):
        return assemble(name, 0x40400000, 'START_ABL', *defines)
    abl = abl_image('abl')
    gzip_abl = abl_image('gzip-abl', '-DTEST_BASE=0xa8080000')
    shifted = abl_image('shifted', '-DTEST_BASE=0xa8200000')
    bad_pointer = abl_image('bad-pointer', '-DTEST_FDT=0xa8000000')
    fw = assemble('fw', 0xa7100000, 'TEST_DXE', PKG/'Drivers/Nx769jRecoveryFatDxe/Trampoline.S').read_bytes()
    img = args.boot.read_bytes()
    packed = img[4096:4096+int.from_bytes(img[8:12],'little')]
    bundle = bytearray(zlib.decompress(packed, 31))
    if len(bundle) - FAT not in (64 << 20, 128 << 20) or struct.unpack_from('<Q',bundle,16)[0] != len(bundle):
        raise ValueError('Invalid normal-boot Image size')
    kernel = assemble('android', BASE+0x1000, 'CHECK_ANDROID', f'-DTEST_IMAGE_SIZE={len(bundle)}').read_bytes()
    entry = INFO + 0x1000
    halt_offset = bundle.index(struct.pack('<I', 0xd503205f), entry, entry + 512)
    stock_bundle = bytearray(bundle)
    stock_bundle[SHIM+192:SHIM+192+len(fw)] = fw
    tango = folder/'tango-bundle.bin'
    tango.write_bytes(stock_bundle)
    del stock_bundle
    struct.pack_into('<I', bundle, INFO+16, 0x14000400)  # diagnostic original entry, b +0x1000
    bundle[0x1000:0x1000+len(kernel)] = kernel
    bundle[SHIM+192:SHIM+192+len(fw)] = fw
    struct.pack_into('<I', bundle, len(bundle) - 4, 0x6e785546)  # Last word of the emulated FAT.
    raw = folder/'bundle.bin'; raw.write_bytes(bundle)
    template = args.abl_fdt.read_bytes()
    expected_tiles = {'shifted': 1, 'bad-pointer': 2, 'truncated': 4, 'overlap': 6, 'gzip-overlap': 6}
    # Older 64 MiB bundles predate the size and BPB checks.
    corrupt = {}
    if b'NX769J-FAT-RAM02' in bundle[entry:entry+0xf000]:
        corrupt = {'invalid-size': (16, 0xffffffff, 2), 'wrong-bpb': (FAT + 32, 0, 3)}
        if len(bundle) - FAT == 128 << 20:
            corrupt['missing-tag'] = (INFO + 144, 0, 3)
        expected_tiles.update({key: val[2] for key, val in corrupt.items()})
    for mode in ('valid', 'gzip', 'tango', *expected_tiles):
        offset = {'gzip': 0x80000, 'tango': 0x80000, 'gzip-overlap': 0x80000, 'shifted': 0x200000}.get(mode, 0)
        fdt = folder/'abl.dtb'; dt = bytearray(template)
        if mode in ('overlap', 'gzip-overlap'):
            value = (0xb7591000).to_bytes(8, 'big')
            if dt.count(value) != 1: raise ValueError('Expected a unique observed initrd-start')
            address = BASE + (len(bundle) if mode == 'gzip-overlap' else INFO)
            dt = dt.replace(value, address.to_bytes(8,'big'))
            if mode == 'gzip-overlap':
                old_end = (0xb7ffe780).to_bytes(8, 'big')
                if dt.count(old_end) != 1: raise ValueError('Expected the observed initrd-end')
                dt = dt.replace(old_end, (address + 4096).to_bytes(8, 'big'))
        elif mode == 'truncated': struct.pack_into('>I',dt,4,24)
        fdt.write_bytes(dt)
        def load(file, addr): return ['-device', f'loader,file={file},addr={addr:#x},force-raw=on']
        if mode in corrupt:
            field, value, _ = corrupt[mode]
            # Edit the emulator copy before reset. A second QEMU loader at
            # the same address can be overwritten by the raw file loader.
            with raw.open('r+b') as stream:
                stream.seek(field)
                stream.write(struct.pack('<I', value))
        trace = folder/(mode+'.log')
        cmd = [args.qemu,'-M','virt,virtualization=on','-cpu','max','-m','3G','-smp','1','-nic','none',
               '-display','none','-serial','none','-monitor','stdio','-semihosting-config','enable=on,target=native',
               *load(tango if mode == 'tango' else raw, BASE + offset), *load(fdt,0xb7390000),
               *load({'shifted': shifted, 'bad-pointer': bad_pointer, 'gzip': gzip_abl, 'tango': gzip_abl, 'gzip-overlap': gzip_abl}.get(mode, abl),0x40400000),
               '-device','loader,addr=0xb7591000,data=0x12345678,data-len=4',
               '-device','loader,addr=0x40400000,cpu-num=0','-d','in_asm','-D',trace]
        with subprocess.Popen(cmd, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE) as proc:
            try:
                if mode == 'tango':
                    # PCs from the installed, hash-pinned Tango Image. Capture
                    # the stock entry and its handoff to the original Linux head.
                    deadline = time.monotonic() + 25
                    while time.monotonic() < deadline and proc.poll() is None:
                        log = trace.read_text(errors='replace').lower() if trace.exists() else ''
                        wrapper = log.find('0xaa334000:')
                        if wrapper >= 0 and '0xa9d0a178:' in log[wrapper:]: break
                        time.sleep(.1)
                    else: raise RuntimeError('Missing Tango to Linux entry in the physical handoff trace')
                elif mode in ('valid', 'gzip'):
                    try:
                        data = proc.communicate(timeout=20)[1]
                    except subprocess.TimeoutExpired as exc:
                        log = trace.read_text(errors='replace')
                        if re.search(rf'0x{BASE+offset+halt_offset:x}:.*\bwfe\b', log, re.I):
                            raise RuntimeError(mode + ': entry halted before BootShim') from exc
                        raise
                    if proc.returncode or b'PASS restored header' not in data: raise RuntimeError(data[-600:])
                else:
                    halt = re.compile(rf'0x{BASE+offset+halt_offset:x}:.*\bwfe\b', re.I)
                    deadline = time.monotonic()+12
                    while time.monotonic()<deadline and proc.poll() is None:
                        log = trace.read_text(errors='replace') if trace.exists() else ''
                        if halt.search(log):
                            break
                        time.sleep(.1)
                    else: raise RuntimeError('Missing early rejection: '+mode)
                    dump = folder / (mode + '.pixels')
                    address = 0xe3940000 + 900 * 4464 + 40 * 4
                    tile_bytes, gap_bytes = 80 * 4, 24 * 4
                    pitch = tile_bytes + gap_bytes
                    size = 8 * pitch
                    proc.stdin.write(f'pmemsave {address:#x} {size} {dump.name}\n'.encode())
                    proc.stdin.flush()
                    deadline = time.monotonic() + 4
                    while not dump.exists() or dump.stat().st_size != size:
                        if time.monotonic() >= deadline: raise RuntimeError('Missing emulated panel readback')
                        time.sleep(.05)
                    pixels = dump.read_bytes()
                    for tile in range(8):
                        color = 255 if tile < expected_tiles[mode] else 0
                        start = tile * pitch
                        expected = bytes([color]) * tile_bytes + bytes(gap_bytes)
                        if pixels[start:start + pitch] != expected:
                            raise RuntimeError(f'{mode}: unexpected panel tile {tile+1}')
                    if '0xa7100000:' in trace.read_text(errors='replace').lower(): raise RuntimeError('FD executed')
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                if mode in corrupt:
                    with raw.open('r+b') as stream:
                        stream.seek(field)
                        stream.write(bundle[field:field+4])
        print('PASS', mode, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('boot','abl-fdt','qemu','llvm-bin'): parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp: check(args, Path(tmp))
