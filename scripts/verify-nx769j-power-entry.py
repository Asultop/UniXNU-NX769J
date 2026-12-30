#!/usr/bin/env python3
"""Build the NX769J board entry twice and validate it in QEMU with a saved pair.

Only temporary RAM fixtures are patched. No disks, USB devices or programmers
are attached. The output directory must be new.
"""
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
import time
import zlib

ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT/'scripts/build-power-on-entry.py'))['build']
BASE, INFO, ENTRY = 0xa8000000, 0x2800000, 0x2801000
SHIM, FAT, FD = 0x2820000, 0x2b21000, 0xa7100000
MAGIC, SHIFT = 0x31454d4954584e55, 0x80000
ANDROID = 8815839
SUFFIX = '.exe' if os.name == 'nt' else ''
KERNEL_CASES = {
    'kernel-min': 64, 'kernel-tail': 65, 'kernel-overlap': SHIFT+127,
    'kernel-max': INFO, 'bad-kernel-short': 63, 'bad-kernel-long': INFO+1,
}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def inspect_entry(raw):
    check(0 < len(raw) <= 0xf000 and ENTRY+len(raw) <= SHIM-0x10000, 'entry or stack limit')
    check(struct.unpack_from('<Q',raw,16)[0] == MAGIC, 'missing entry generation tag')
    check(struct.unpack_from('<I',raw,12)[0] == 0x14000003, 'entry must branch over the tag')
    # The detached 64-byte forward copy must loop back to its own start.
    loop = bytes.fromhex('2518c1a8')
    start = raw.index(loop,0,512)
    branch = struct.unpack_from('<I',raw,start+36)[0]
    offset = ((branch >> 5) & 0x7ffff)
    if offset & 0x40000:
        offset -= 0x80000
    check((branch & 0xff00001f) == 0x54000003 and 36+offset*4 == 0, 'copy branch leaves trampoline')
    final = raw.index(struct.pack('<I',0xd61f0080),start,start+256)
    check(start % 8 == 0 and (final+4-start) % 8 == 0, 'detached copy alignment')
    # Resolve the two ADRs used for the scratch copy and the fixed-placement
    # CBZ. A shifted branch must never point back to overwritten shim text.
    targets = {}
    for at in range(0,start,4):
        word = struct.unpack_from('<I',raw,at)[0]
        reg = word & 31
        if (word & 0x9f000000) == 0x10000000 and reg in (9,10):
            delta = (((word >> 5) & 0x7ffff) << 2) | ((word >> 29) & 3)
            targets[reg] = at + (delta if delta < 0x100000 else delta-0x200000)
        if (word & 0xff00001f) == 0xb4000014:
            targets[20] = at+((word >> 5) & 0x7ffff)*4
    check(targets == {9:start,10:final+4,20:start+56}, 'detached range or direct target')
    return dict(copy_offset=start, branch_to_bootshim=final, detached_bytes=final+4-start)


def packed_pair(folder):
    record = json.loads((folder/'manifest.json').read_bytes())
    ref = record['vendor_boot_a']
    boot = (folder/'boot.img').read_bytes()
    vendor = (folder/'vendor_boot.img').read_bytes()
    check(len(boot)==len(vendor)==96<<20 and sha(boot)==record['output_sha256'] and
          sha(vendor)==ref['output_sha256'], 'reference carrier hashes')
    bundle = zlib.decompress(boot[4096:],31)
    check(len(bundle)==FAT+(64<<20) and struct.unpack_from('<Q',bundle,16)[0]==len(bundle) and
          sha(bundle)==record['bundle_sha256_after'] and not any(bundle[INFO+256:INFO+320]),
          'bundle or reserved timing slot')
    n = ref['xnup_bytes']
    ramdisk = vendor[4096:4096+ref['layout']['ramdisk_bytes']]
    check(n+ANDROID==len(ramdisk) and sha(ramdisk[:n])==record['xnup_sha256']==ref['xnup_sha256']
          and zlib.crc32(ramdisk[n:])==0x315df825, 'XNUP or Android suffix')
    return bundle, ramdisk, n


def compile_probe(llvm, work, shift, fdt):
    prefix = work/'abl'
    src = ROOT/'firmware/power-on/diagnostic.S'
    def assemble(source, name, address, *flags):
        elf, binary = name.with_suffix('.elf'), name.with_suffix('.bin')
        subprocess.run([llvm/('clang'+SUFFIX),'--target=aarch64-none-elf','-nostdlib',
                        '-Wl,-Ttext,'+hex(address),'-Wl,-e,_start','-I',
                        ROOT/'firmware/Platforms/ZTE/nx769jPkg/Include',*flags,source,'-o',elf],check=True)
        subprocess.run([llvm/('llvm-objcopy'+SUFFIX),'-j','.text','-O','binary',elf,binary],check=True)
        return binary
    assemble(src,prefix,0x40400000,'-DSTART_ABL','-DTEST_BASE='+hex(BASE+shift),'-DTEST_FDT='+hex(fdt))
    # The original BootShim copies this observer from its normal FD offset.
    test = work/'end.S'
    test.write_text('''.text
.global _start
_start:
    mov x11, #0x40410000
    isb
    mrs x12, cntvct_el0
    mrs x13, cntfrq_el0
    mrs x14, CurrentEL
    stp x0, x14, [x11]
    stp x12, x13, [x11,#16]
    dsb sy
1:  wfe
    b 1b
''')
    return assemble(test,work/'end',FD).read_bytes()


def emulate(args, base, vendor, xnup, entry, case, work):
    shifted = case not in ('fixed', 'fixed-large')
    shift = SHIFT if shifted else 0
    large = case in ('large', 'fixed-large')
    bad = case in ('bad-suffix', 'bad-kernel-short', 'bad-kernel-long')
    fdt = 0xb5000000 if large else 0xb0000000
    start = fdt + 0x200000
    payload = vendor[xnup:] if large else vendor
    if case == 'bad-suffix':
        payload = payload[:-1]+bytes([payload[-1]^1])
    n = 0 if large else xnup
    probe = compile_probe(args.llvm_bin,work,shift,fdt)
    bundle = bytearray(base)
    if case in KERNEL_CASES:
        size = KERNEL_CASES[case]
        struct.pack_into('<Q',bundle,INFO+8,size)
        # Mark bytes on each side of the copy/CRC boundary. Keep the Linux
        # Image header executable and the boot info outside the file intact.
        at = max(64, min(INFO-128, (size & ~63)-64))
        bundle[at:at+128] = bytes(range(1,129))
    if large:
        bundle.extend(bytes(64<<20))
        struct.pack_into('<Q',bundle,16,len(bundle))
        struct.pack_into('<I',bundle,FAT+32,(128<<20)//512)
    # Only this disposable diagnostic copy receives a stale timing block,
    # a test FD and guard patterns. Preserve both production transport files.
    bundle[ENTRY:ENTRY+0xf000] = entry.ljust(0xf000,b'\0')
    bundle[INFO+256:INFO+320] = bytes([0xa5])*64
    bundle[SHIM+192:SHIM+192+len(probe)] = probe
    bundle[-64:] = bytes(range(64))
    if shift:
        bundle[-shift:-shift+4096] = bytes([0x69])*4096
    guard = bytes([0x36])*4096
    (work/'guard.bin').write_bytes(guard)
    if bad:
        # The low destination and all shifted kernel bytes must survive
        # refusal, including a late failure at the Android prefix check.
        (work/'low.bin').write_bytes(bytes([0x95])*shift)
    (work/'bundle.bin').write_bytes(bundle)
    (work/'vendor.bin').write_bytes(payload)
    dt = args.abl_fdt.read_bytes()
    for old,new in ((0xb7591000,start),(0xb7ffe780,start+len(payload))):
        key=old.to_bytes(8,'big')
        check(dt.count(key)==1, 'missing saved ABL initrd bounds')
        dt=dt.replace(key,new.to_bytes(8,'big'))
    (work/'tree.bin').write_bytes(dt)
    log = work/'trace.log'
    def load(file, at):
        return ['-device',f'loader,file={file}.bin,addr={at:#x},force-raw=on']
    cmd = [args.qemu,'-M','virt,virtualization=on','-cpu','max','-m','3G','-smp','1',
           '-nic','none','-display','none','-serial','none','-monitor','stdio','-d','in_asm','-D',log,
           *load('guard',BASE-4096),*(load('low',BASE) if bad else []),
           *load('bundle',BASE+shift),*load('guard',BASE+shift+len(bundle)),
           *load('tree',fdt),*load('vendor',start),*load('abl',0x40400000),
           '-device','loader,addr=0x40400000,cpu-num=0']
    halt = (BASE+ENTRY+shift+entry.index(struct.pack('<I',0xd503205f),0,512)
            if bad else FD+probe.index(struct.pack('<I',0xd503205f)))
    with subprocess.Popen(cmd,cwd=work,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE) as proc:
        try:
            deadline=time.monotonic()+35
            while time.monotonic()<deadline and proc.poll() is None:
                text=log.read_text(errors='replace').lower() if log.exists() else ''
                if re.search(rf'0x{halt:x}:.*\bwfe\b',text):
                    break
                time.sleep(.05)
            else:
                raise RuntimeError(f'{case}: did not reach {halt:#x}')
            if bad:
                check('0xa7100000:' not in text, 'rejected payload reached the detached copy')
                requests=[(BASE-4096,4096+shift+INFO,'rejected')]
            else:
                requests=[(BASE-4096,len(bundle)+8192,'result'),(FD,3<<20,'fd'),
                          (fdt,len(dt),'fdt'),(0x40410000,32,'abi'),(start,len(payload),'vendor-return')]
            # The Windows monitor can lose queued commands while it drains
            # a large pmemsave. Wait for each exact size before the next one.
            for at,size,name in requests:
                target = work/(name+'.bin')
                proc.stdin.write(f'pmemsave {at:#x} {size} {target.name}\n'.encode())
                proc.stdin.flush()
                deadline = time.monotonic()+90
                while not target.exists() or target.stat().st_size != size:
                    if proc.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError(f'{case}: incomplete QEMU readback for {name}')
                    time.sleep(.05)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    if bad:
        refused = (work/'rejected.bin').read_bytes()
        check(refused == guard + bytes([0x95])*shift + bundle[:INFO],
              f'{case}: relocation began before validation completed')
        return dict(case=case, rejected=True, kernel_untouched=True)
    result = (work/'result.bin').read_bytes()
    check(len(result)==len(bundle)+8192 and result[:4096]==guard and
          result[-4096:]==(bundle[-shift:-shift+4096] if shift else guard), 'copy escaped its exact span')
    view = memoryview(result)[4096:-4096]
    # Only the boot-info fields, timing block and the shim stack may change.
    for left,right in [(0,INFO+80),(INFO+184,INFO+256),(INFO+320,ENTRY+0xf000),(SHIM,len(bundle))]:
        check(view[left:right]==memoryview(bundle)[left:right],f'changed bytes at {left:#x}..{right:#x}')
    check((work/'fd.bin').read_bytes()==bundle[SHIM+192:SHIM+192+(3<<20)], 'BootShim FD copy')
    check((work/'vendor-return.bin').read_bytes()==payload,'vendor or Android bytes changed')
    adjusted = dt.replace(start.to_bytes(8,'big'),(start+n).to_bytes(8,'big'))
    check((work/'fdt.bin').read_bytes()==adjusted,'unexpected FDT edit')
    fdt_arg, el, now, hz = struct.unpack('<4Q',(work/'abi.bin').read_bytes())
    check(fdt_arg==fdt and el in (4,8), 'BootShim FDT or exception level')
    check(struct.unpack_from('<5Q',view,INFO+80)==(fdt,len(dt),start+n,len(payload)-n,el), 'boot-info fields')
    file_size=struct.unpack_from('<Q',view,INFO+8)[0]
    check(struct.unpack_from('<3I',view,INFO+120)==(zlib.crc32(view[:file_size]),zlib.crc32(adjusted),
          zlib.crc32(payload[n:])), 'kernel, FDT or Android CRC')
    check(struct.unpack_from('<QQI',view,INFO+160)==((start,n,zlib.crc32(payload[:n])) if n else (0,0,0)),
          'vendor CRC or bounds')
    tag,fold,t0,t1,t2,freq,offset,packed=struct.unpack_from('<8Q',view,INFO+256)
    check(tag==MAGIC and fold==tag^t0^t1^t2^freq^offset^packed and 0<t0<=t1<=t2<=now and
          hz==freq and (offset,packed)==(shift,len(bundle)), 'timing record')
    return dict(case=case,shift=shift,bytes=len(bundle),kernel_bytes=file_size,
                relocated=len(bundle) if shifted else 0,
                crc=True,bootshim=True,guards=True,entry_time=True)


def run(args):
    check(not args.out.exists() and not args.out.is_symlink(), 'use a fresh output directory')
    bundle, vendor, size = packed_pair(args.reference)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as directory:
        tmp=Path(directory)
        local=shutil.copytree(args.libfdt,tmp/'libfdt')
        first, second = tmp/'first.bin',tmp/'second.bin'
        for dst in (first,second):
            BUILD(args.llvm_bin,local,dst)
        entry = first.read_bytes()
        check(entry==second.read_bytes(), 'nonreproducible entry')
        layout = inspect_entry(entry)
        results = []
        for name in ('fixed','gzip','bad-suffix','large','fixed-large',*KERNEL_CASES):
            with tempfile.TemporaryDirectory(dir=tmp) as scratch:
                row = emulate(args,bundle,vendor,size,entry,name,Path(scratch))
                results.append(row)
                print('PASS',name,flush=True)
        report = dict(device_access=False, hardware_qualified=False,entry_sha256=sha(entry),
                      entry_bytes=len(entry),reference_bundle_sha256=sha(bundle),abl_fdt_sha256=sha(args.abl_fdt.read_bytes()),
                      layout=layout, cases=results)
        args.out.mkdir()
        with (args.out/'entry.bin').open('xb') as f:
            f.write(entry)
        (args.out/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
        print('entry',sha(entry))


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('llvm-bin','libfdt','reference','abl-fdt','qemu','out'):
        cli.add_argument('--'+name,type=Path,required=True)
    run(cli.parse_args())
