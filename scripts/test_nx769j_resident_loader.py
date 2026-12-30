#!/usr/bin/env python3
"""Run the resident EFI prototype under EDK2 on QEMU with read-only FAT media."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[1]
TOOLS = runpy.run_path(str(ROOT/'scripts/test_nx769j_native_loader.py'))


def volume(path, loader, payload):
    from pyfatfs.PyFat import PyFat
    from pyfatfs.PyFatFS import PyFatFS
    path.touch()
    fat = PyFat()
    capacity = 128 if payload is not None and len(payload) > (60 << 20) else 64
    fat.mkfs(str(path), PyFat.FAT_TYPE_FAT16, size=capacity*1024*1024, label='NX769JXNUP')
    fat.close()
    with PyFatFS(str(path)) as fs:
        fs.makedirs('/EFI/BOOT')
        fs.writebytes('/EFI/BOOT/BOOTAA64.EFI', loader)
        if payload is not None:
            fs.writebytes('/NX769J.XNUP', payload)
    with PyFatFS(str(path), read_only=True) as fs:
        assert fs.readbytes('/EFI/BOOT/BOOTAA64.EFI') == loader
        if payload is not None: assert fs.readbytes('/NX769J.XNUP') == payload


def run(args):
    args.out.mkdir(parents=True, exist_ok=False)
    diag = args.diagnostic.read_bytes()
    default = args.default.read_bytes()
    good = TOOLS['kernel_fixture']()
    struct.pack_into('<II', good, 512, 0xf9400c00, 0xd65f03c0)
    fixture_adt = runpy.run_path(str(ROOT/'scripts/test_nx769j_adt.py'))['fixture']()
    def payload(kernel=good, tag=True, command=b'-v serial=3\0', adt=fixture_adt):
        entries = [('kernel', bytes(kernel)), ('cmdline', command), ('devicetree', adt)]
        if tag: entries.append(('diagnostic', b'NX769J-UEFI-PROBE-1\0'))
        return TOOLS['PACK'](entries)
    broken = bytearray(payload()); broken[0] ^= 1
    fixups = bytearray(good)
    struct.pack_into('<II', fixups, 16, 4, 448)
    struct.pack_into('<4I', fixups, 464, 0x80000034, 16, 600, 28)
    cases = [('valid', diag, payload(), '0x0000000000000000', 'ENTRY_RETURNED'),
        ('bad-xnup', diag, bytes(broken), '0x8000000000000021', None),
        ('no-diagnostic-tag', diag, payload(tag=False), '0x8000000000000003', None),
        ('fixups-pending', diag, payload(fixups), '0x8000000000000003', 'FIXUPS_PENDING'),
        ('bad-command', diag, payload(command=b'-v'), '0x8000000000000021', None),
        ('bad-adt', diag, payload(adt=b'bad-tree'), '0x8000000000000021', 'ADT_REJECTED'),
        ('foreign-adt', diag, payload(adt=fixture_adt.replace(b'nubia,nx769j',b'nubia,nx789j')), '0x8000000000000021', 'ADT_REJECTED'),
        ('missing-payload', diag, None, '0x800000000000000e', None),
        ('default-refuses-entry', default, payload(), '0x8000000000000003', None)]
    cases.append(('threaded-starts',diag,payload(TOOLS['threaded_fixture']()),
                  '0x8000000000000003','KERNEL_SELF_RELOCATION_PENDING'))
    if args.native_kernel:
        cases.append(('native-kernel-fixups', diag, payload(args.native_kernel.read_bytes()),
                      '0x8000000000000003', 'FIXUPS_PENDING'))
    if args.adt:
        cases.append(('r93b-adt',diag,payload(adt=args.adt.read_bytes()),'0x0000000000000000','ENTRY_RETURNED'))
    if args.standalone_kernel:
        cases.append(('standalone-kernel',diag,payload(args.standalone_kernel.read_bytes()),
                      '0x8000000000000003','KERNEL_SELF_RELOCATION_PENDING'))
    if getattr(args, 'xnu_entry', None):
        entry_loader = args.xnu_entry.read_bytes()
        fileset = bytearray(good); struct.pack_into('<I',fileset,12,12)
        cases += [('entry-no-threaded-metadata',entry_loader,payload(tag=False),'0x8000000000000003',None),
                  ('entry-refuses-diagnostic',entry_loader,payload(TOOLS['threaded_fixture']()),'0x8000000000000003',None),
                  ('entry-refuses-fileset',entry_loader,payload(fileset,tag=False),'0x8000000000000021',None),
                  ('entry-refuses-chained',entry_loader,payload(fixups,tag=False),'0x8000000000000003','FIXUPS_PENDING'),
                  ('entry-refuses-foreign-adt',entry_loader,payload(TOOLS['threaded_fixture'](),tag=False,
                       adt=fixture_adt.replace(b'nubia,nx769j',b'nubia,nx789j')),'0x8000000000000021',None)]
        for label,command in [('default-profile',b'-v\0'),
                              ('all-profile',b'nx769j-bringup=all cpumask=1\0'),
                              ('multiple-cpus',b'nx769j-bringup=platform cpumask=0xfd\0'),
                              ('duplicate-profile',b'nx769j-bringup=platform nx769j-bringup=platform cpumask=1\0'),
                              ('duplicate-bare-profile',b'nx769j-bringup=platform nx769j-bringup cpumask=1\0'),
                              ('bare-cpumask',b'nx769j-bringup=platform cpumask=1 cpumask\0')]:
            cases.append(('entry-refuses-'+label,entry_loader,
                          payload(TOOLS['threaded_fixture'](),tag=False,command=command),'0x8000000000000003',None))
    if getattr(args,'case',None):
        unknown=set(args.case)-{case[0] for case in cases}
        if unknown:raise ValueError('unknown cases: '+', '.join(sorted(unknown)))
        cases=[case for case in cases if case[0] in args.case]
    report = {'role':'EFI diagnostic execution','runtime_qualified':False,'device_write':False,
              'loaders':{'diagnostic':hashlib.sha256(diag).hexdigest(),
                         'default':hashlib.sha256(default).hexdigest()}, 'cases':[]}
    for name, loader, blob, status, marker in cases:
        folder = args.out/name; folder.mkdir()
        media = folder/'esp.img'; variables = folder/'vars.fd'; log = folder/'serial.log'
        volume(media, loader, blob)
        shutil.copyfile(args.qemu/'share/edk2-arm-vars.fd', variables)
        cmd = [str(args.qemu/'qemu-system-aarch64.exe'), '-machine', 'virt', '-cpu', 'cortex-a72',
            '-m', '512M', '-smp', '1', '-display', 'none', '-monitor', 'none', '-serial', f'file:{log}',
            '-drive', f'if=pflash,format=raw,readonly=on,file={args.qemu}/share/edk2-aarch64-code.fd',
            '-drive', f'if=pflash,format=raw,file={variables}',
            '-drive', f'if=none,id=esp,format=raw,readonly=on,file={media}',
            '-device', 'virtio-blk-pci,drive=esp', '-nic', 'none', '-no-reboot']
        result = subprocess.run(cmd, capture_output=True, timeout=45)
        data = log.read_bytes()
        assert result.returncode == 0, (name, result.stderr)
        assert b'BS_RESIDENT=1' in data and b'QEMU_DONE' in data, name
        assert ('status='+status).encode() in data, (name, data[-1000:])
        if marker: assert marker.encode() in data, name
        assert (b'ENTRY_RETURNED' in data) == (name in ('valid','r93b-adt')), name
        if args.require_memory_map and name in ('valid','r93b-adt'):
            assert b'stage=memory-map verified=1 excluded=1 kept_bytes=4096 outside=0' in data, name
        record = {'name':name,'status':status,'entry_returned':name in ('valid','r93b-adt'),
                  'boot_services_resident':True,'log_sha256':hashlib.sha256(data).hexdigest(),
                  'payload_sha256':hashlib.sha256(blob).hexdigest() if blob else None,'command':cmd}
        report['cases'].append(record)
        (args.out/'result.json').write_text(json.dumps(report,indent=2)+'\n')
        print('PASS EFI', name, status, flush=True)
    return report


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--diagnostic',type=Path,required=True)
    cli.add_argument('--default',type=Path,required=True,help='default prototype compiled with QEMU shutdown only')
    cli.add_argument('--qemu',type=Path,default=Path('C:/Program Files/qemu'))
    cli.add_argument('--out',type=Path,required=True)
    cli.add_argument('--adt',type=Path,help='also run a tagged diagnostic using the actual board ADT')
    cli.add_argument('--require-memory-map',action='store_true',help='require live EFI allocation-map and exclusion readback marker')
    cli.add_argument('--standalone-kernel',type=Path,help='also inspect the actual self-relocating native kernel')
    cli.add_argument('--native-kernel',type=Path,help='also verify refusal of the actual native chained-fixup image')
    cli.add_argument('--xnu-entry',type=Path,help='also exercise the experimental XNU loader refusal paths')
    cli.add_argument('--case',action='append',help='run only a named case; repeatable')
    run(cli.parse_args())
