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
BASE, INFO, SHIM = 0xa8000000, 0x2800000, 0x2820000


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
    abl = assemble('abl', 0x40400000, 'START_ABL')
    kernel = assemble('android', BASE+0x1000, 'CHECK_ANDROID').read_bytes()
    fw = assemble('fw', 0xa7100000, 'TEST_DXE', PKG/'Drivers/Nx769jRecoveryFatDxe/Trampoline.S').read_bytes()
    img = args.boot.read_bytes()
    packed = img[4096:4096+int.from_bytes(img[8:12],'little')]
    bundle = bytearray(zlib.decompress(packed, 31))
    if len(bundle) != 0x6b21000 or struct.unpack_from('<Q',bundle,16)[0] != len(bundle):
        raise ValueError('Invalid normal-boot Image size')
    entry = INFO + 0x1000
    halt_offset = bundle.index(struct.pack('<I', 0xd503205f), entry, entry + 256)
    rejection = re.compile(rf'0x{BASE+halt_offset:x}:.*\bwfe\b', re.I)
    struct.pack_into('<I', bundle, INFO+16, 0x14000400)  # diagnostic original entry, b +0x1000
    bundle[0x1000:0x1000+len(kernel)] = kernel
    bundle[SHIM+192:SHIM+192+len(fw)] = fw
    raw = folder/'bundle.bin'; raw.write_bytes(bundle)
    template = args.abl_fdt.read_bytes()
    for mode in ('valid', 'overlap', 'truncated'):
        fdt = folder/'abl.dtb'; dt = bytearray(template)
        if mode == 'overlap':
            value = (0xb7591000).to_bytes(8, 'big')
            if dt.count(value) != 1: raise ValueError('Expected a unique observed initrd-start')
            dt = dt.replace(value, (BASE+INFO).to_bytes(8,'big'))
        elif mode == 'truncated': struct.pack_into('>I',dt,4,24)
        fdt.write_bytes(dt)
        def load(file, addr): return ['-device', f'loader,file={file},addr={addr:#x},force-raw=on']
        trace = folder/(mode+'.log')
        cmd = [args.qemu,'-M','virt,virtualization=on','-cpu','max','-m','2G','-smp','1','-nic','none',
               '-display','none','-serial','none','-monitor','none','-semihosting-config','enable=on,target=native',
               *load(raw, BASE), *load(fdt,0xb7390000), *load(abl,0x40400000),
               '-device','loader,addr=0xb7591000,data=0x12345678,data-len=4',
               '-device','loader,addr=0x40400000,cpu-num=0','-d','in_asm','-D',trace]
        with subprocess.Popen(cmd,stderr=subprocess.PIPE) as proc:
            try:
                if mode == 'valid':
                    data = proc.communicate(timeout=20)[1]
                    if proc.returncode or b'PASS restored header' not in data: raise RuntimeError(data[-600:])
                else:
                    deadline = time.monotonic()+12
                    while time.monotonic()<deadline and proc.poll() is None:
                        if trace.is_file() and rejection.search(trace.read_text(errors='replace')):
                            break
                        time.sleep(.1)
                    else: raise RuntimeError('Missing early rejection: '+mode)
                    if '0xa7100000:' in trace.read_text(errors='replace').lower(): raise RuntimeError('FD executed')
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        print('PASS', mode, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('boot','abl-fdt','qemu','llvm-bin'): parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp: check(args, Path(tmp))
