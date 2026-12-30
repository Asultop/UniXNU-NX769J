#!/usr/bin/env python3
"""Execute the real EFI EL1 handoff and trace an exact standalone XNU image.

The fixture checks the CPU transition and boot_args independently of XNU.
The native case proves entry instruction execution only, never phone boot.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[1]
RESIDENT = runpy.run_path(str(ROOT/'scripts/test_nx769j_resident_loader.py'))
PACK = RESIDENT['TOOLS']['PACK']
LLVM = Path('C:/Users/Alivn/Android/Sdk/ndk/28.0.13004108/toolchains/llvm/prebuilt/windows-x86_64/bin')


def fixture(folder):
    # A genuine MMU-off entry, with no return through the firmware stack.
    source = folder/'entry.S'
    source.write_text('''
.text
.global _start
_start:
    mrs x2, sctlr_el1
    tst x2, #1
    b.ne fail
    tst x2, #4
    b.ne fail
    tst x2, #0x1000
    b.ne fail
    mrs x2, CurrentEL
    cmp x2, #4
    b.ne fail
    ldr x2, [x0, #8]
    ldr x3, [x0, #16]
    eor x2, x2, x3
    tst x2, #0x1fffff
    b.ne fail
    ldr x2, [x0, #24]
    mov x3, #0x10000000
    cmp x2, x3
    b.ne fail
    ldr x2, [x0, #1144]
    sub x3, x3, #4096
    cmp x2, x3
    b.ne fail
    adr x1, good
    b output
fail:
    adr x1, bad
output:
    mov x0, #4
    hlt #0xf000
    mov x0, #0x18
    mov x1, #0x26
    movk x1, #2, lsl #16
    hlt #0xf000
good: .asciz "NX769J EL1_HANDOFF_PASS\\n"
bad: .asciz "NX769J EL1_HANDOFF_FAIL\\n"
''')
    obj, raw = folder/'entry.o', folder/'entry.bin'
    subprocess.run([str(LLVM/'clang.exe'),'--target=aarch64-none-elf','-c',str(source),'-o',str(obj)],check=True)
    subprocess.run([str(LLVM/'llvm-objcopy.exe'),'-O','binary','--only-section=.text',str(obj),str(raw)],check=True)
    blob = bytearray(8192)
    struct.pack_into('<8I',blob,0,0xfeedfacf,0x100000c,0xc0000002,2,3,512,0,0)
    struct.pack_into('<II16s4Q4I',blob,32,0x19,152,b'__TEXT',0xfffffff007004000,4096,0,4096,5,5,1,0)
    struct.pack_into('<16s16sQQI',blob,104,b'__thread_starts',b'__TEXT',0xfffffff007004400,8,1024)
    struct.pack_into('<II',blob,1024,1,0xffffffff)
    struct.pack_into('<II16s4Q4I',blob,184,0x19,72,b'__DATA',0xfffffff007005000,4096,4096,4096,3,3,0,0)
    struct.pack_into('<4I',blob,256,5,288,6,68)
    struct.pack_into('<Q',blob,528,0xfffffff007004260)
    code=raw.read_bytes()
    if len(code)>400: raise ValueError('fixture code overlaps metadata')
    blob[608:608+len(code)]=code
    return bytes(blob)


def run(args):
    loader=args.loader.read_bytes(); adt=args.adt.read_bytes()
    native = args.kernel.read_bytes() if args.kernel else None
    extras = []
    inputs = getattr(args, 'resident_inputs', None)
    if inputs:
        # The entry-only EFI build accepts the three mapped payloads. Only
        # the board FV loader can install the linked driver bundle.
        pins = json.loads((inputs / 'inputs.json').read_bytes())['members']
        extras = [(name, (inputs / name).read_bytes())
                  for name in ('trustcache', 'ramdisk', 'gpuaddon')]
        if 'adsp-pair' in pins:
            extras.append(('adsp-pair', (inputs/'adsp-pair').read_bytes()))
        members = [('devicetree', adt), *extras]
        if native is not None:
            members.append(('kernel', native))
        for name, data in members:
            if hashlib.sha256(data).hexdigest() != pins[name]:
                raise ValueError('resident input mismatch: ' + name)
    args.out.mkdir(parents=True,exist_ok=False)
    report={'role':'EL1 kernel-entry verification','device_write':False,
            'runtime_qualified':False,'loader_sha256':hashlib.sha256(loader).hexdigest(),'cases':[]}
    cases=[('cpu-contract',fixture(args.out))]
    if args.kernel:
        # Do not silently test a fileset or a different kernel's trace.
        audit=runpy.run_path(str(ROOT/'scripts/audit-nx769j-native-kernel.py'))['audit'](args.kernel)
        report['native_metadata']=audit
        cases.append(('native-xnu',native))
    for name,kernel in cases:
        folder=args.out/name;folder.mkdir()
        media=folder/'esp.img';variables=folder/'vars.fd';log=folder/'serial.log';trace=folder/'instructions.log'
        payload=PACK([('kernel',kernel),('cmdline',b'-v serial=3 cpumask=1 nx769j-bringup=platform\0'),('devicetree',adt),*extras])
        RESIDENT['volume'](media,loader,payload)
        shutil.copyfile(args.qemu/'share/edk2-arm-vars.fd',variables)
        cmd=[str(args.qemu/'qemu-system-aarch64.exe'),'-machine','virt','-cpu','max','-m','1024M',
             '-smp','1','-display','none','-monitor','none','-serial',f'file:{log}',
             '-semihosting-config','enable=on,target=native',
             '-drive',f'if=pflash,format=raw,readonly=on,file={args.qemu}/share/edk2-aarch64-code.fd',
             '-drive',f'if=pflash,format=raw,file={variables}',
             '-drive',f'if=none,id=esp,format=raw,readonly=on,file={media}',
             '-device','virtio-blk-pci,drive=esp','-nic','none','-no-reboot']
        if name=='native-xnu':cmd+=['-d','in_asm','-D',str(trace)]
        timed_out=False
        try:result=subprocess.run(cmd,capture_output=True,timeout=25)
        except subprocess.TimeoutExpired as timeout:result=timeout;timed_out=True
        serial=log.read_bytes()
        if b'stage=xnu-entry el=1' not in serial:raise AssertionError(serial[-1800:])
        if extras and b'stage=payload-map TrustCache=1 PackedRAMDisk=1 GpuAddon=1' not in serial:
            raise AssertionError('missing EFI payload mapping')
        if any(k == 'adsp-pair' for k, _ in extras) and b'stage=adsp private=1 submitted=0' not in serial:
            raise AssertionError('missing private ADSP firmware map')
        if name=='cpu-contract':
            output=(result.stdout or b'')+(result.stderr or b'')
            if timed_out or b'EL1_HANDOFF_PASS' not in output or b'EL1_HANDOFF_FAIL' in output:
                raise AssertionError((serial[-1000:],output))
            (folder/'semihost.log').write_bytes(output)
        else:
            match=re.search(rb'entry_pa=0x([0-9a-f]+)',serial)
            if not match:raise AssertionError('missing physical entry address')
            entry=int(match[1],16)
            executed=any(re.match(r'0x0*'+format(entry,'x')+r':',line) for line in trace.read_text(errors='replace').splitlines())
            if not executed:raise AssertionError('native XNU entry not executed')
            address_check=runpy.run_path(str(ROOT/'scripts/check-nx769j-entry-trace.py'))['check'](args.kernel,trace)
            (folder/'address-check.json').write_text(json.dumps(address_check,indent=2)+'\n')
            if not address_check['passed']:
                raise AssertionError('native text differs from linked addresses: '+str(address_check['slides']))
        record={'name':name,'kernel_sha256':hashlib.sha256(kernel).hexdigest(),
                'payload_sha256':hashlib.sha256(payload).hexdigest(),'serial_sha256':hashlib.sha256(serial).hexdigest(),
                'passed':True,'timed_out':timed_out,'command':cmd}
        if trace.exists():record['trace_sha256']=hashlib.sha256(trace.read_bytes()).hexdigest()
        report['cases'].append(record)
        (args.out/'result.json').write_text(json.dumps(report,indent=2)+'\n')
        print('PASS',name,flush=True)
    return report


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--loader',type=Path,required=True)
    cli.add_argument('--adt',type=Path,required=True)
    cli.add_argument('--resident-inputs', type=Path,
                     help='verify prepared input hashes and map the three resident ADT payloads')
    cli.add_argument('--kernel',type=Path)
    cli.add_argument('--qemu',type=Path,default=Path('C:/Program Files/qemu'))
    cli.add_argument('--out',type=Path,required=True)
    run(cli.parse_args())
