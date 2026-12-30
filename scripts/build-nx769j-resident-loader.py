#!/usr/bin/env python3
"""Build the NX769J resident EFI loader prototype in a new output directory."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def build(args):
    for part in ('MdePkg/Include/Uefi.h', 'MdePkg/Include/AArch64/ProcessorBind.h'):
        if not (args.mu/part).is_file():
            raise ValueError(f'missing Mu header {part}')
    args.out.mkdir(parents=True, exist_ok=False)
    obj, efi = args.out/'ResidentLoader.obj', args.out/'loader.efi'
    command = [args.clang, '--target=aarch64-pc-windows-msvc', '-O2', '-ffreestanding',
        '-fno-builtin', '-fno-stack-protector', '-fshort-wchar', '-mgeneral-regs-only', '-mstrict-align',
        '-Wall', '-Wextra', '-Werror', '-Wno-unknown-pragmas',
        '-I', str(args.mu/'MdePkg/Include'), '-I', str(args.mu/'MdePkg/Include/AArch64')]
    resident=getattr(args,'resident_input',None)
    fv=getattr(args,'fv_core',None)
    if fv:
        if not resident: raise ValueError('FV driver needs a paired resident payload')
        command+=['-DNX_LOADER_FV=1','-I',str(fv/'package/UniXNUPkg/Include')]
    split=getattr(args,'vendor_xnup',False)
    if split:
        if not fv:raise ValueError('vendor XNUP requires the FV protocol')
        command.append('-DNX_LOADER_VENDOR_XNUP=1')
    if resident:
        if args.diagnostic or args.qemu_test or not args.xnu_entry:
            raise ValueError('resident mode needs --xnu-entry without diagnostic switches')
        fields=(resident/'cmdline').read_bytes().rstrip(b'\0').decode().split()
        if 'cpumask=0xfd' in fields and not getattr(args,'release_cpu0',False):
            raise ValueError('seven-core Resident requires --release-cpu0')
        import runpy
        metadata = json.loads((resident/'inputs.json').read_bytes())
        fan_auto = metadata.get('fan_auto', False)
        if type(fan_auto) is not bool:
            raise ValueError('invalid observer fan policy')
        observer=runpy.run_path(str(ROOT/'scripts/build-nx769j-early-cdc.py'))['build'](
            args.out/'observer.bin', fan_auto=fan_auto)
        if (b'NX769J FAN observer cutoff=1' in observer) != fan_auto:
            raise ValueError('observer fan cutoff mismatch')
        if not observer or len(observer)>47*4096:raise ValueError('observer exceeds low allocation')
        header=(resident/'ResidentBinding.h').read_text()
        header+='\nstatic const UINT8 nx_observer[] = {'+','.join(map(str,observer))+'};\n'
        (args.out/'ResidentBinding.h').write_text(header)
        command+=['-DNX_LOADER_RESIDENT=1','-I',str(args.out),'-I',str(args.console_source)]
    if getattr(args,'release_cpu0',False):
        if not resident or '#define NX_LOADER_XNU_UFS 1' not in header:
            raise ValueError('CPU0 release requires the native XNU UFS resident binding')
        command.append('-DNX_LOADER_RELEASE_CPU0=1')
    if args.diagnostic: command.append('-DNX_LOADER_DIAGNOSTIC=1')
    xnu_entry = getattr(args, 'xnu_entry', False)
    if xnu_entry and args.diagnostic:
        raise ValueError('XNU entry and tagged diagnostics are separate loader builds')
    if xnu_entry: command.append('-DNX_LOADER_XNU_ENTRY=1')
    if args.qemu_test: command.append('-DNX_LOADER_QEMU_TEST=1')
    command += ['-c', str(ROOT/'firmware/xnup/ResidentLoader.c'), '-o', str(obj)]
    subprocess.run(command, check=True)
    stack_obj = args.out/'StackProbe.obj'
    stack = [args.clang, '--target=aarch64-pc-windows-msvc', '-c',
             str(ROOT/'firmware/xnup/StackProbe.S'), '-o', str(stack_obj)]
    subprocess.run(stack, check=True)
    objects = [obj, stack_obj]
    commands = [command, stack]
    if xnu_entry:
        entry_obj = args.out/'Nx769jEnter.obj'
        entry = [args.clang, '--target=aarch64-pc-windows-msvc', '-c',
                 str(ROOT/'firmware/xnup/Nx769jEnter.S'), '-o', str(entry_obj)]
        subprocess.run(entry, check=True)
        objects.append(entry_obj); commands.append(entry)
    link = [args.linker, '/subsystem:efi_boot_service_driver' if fv else '/subsystem:efi_application', '/entry:efi_main', '/nodefaultlib',
            '/machine:arm64', '/timestamp:0', '/out:'+str(efi), *map(str, objects)]
    subprocess.run(link, check=True)
    data = efi.read_bytes()
    pe = struct.unpack_from('<I', data, 60)[0]
    if (data[:2] != b'MZ' or data[pe:pe+4] != b'PE\0\0' or
        struct.unpack_from('<H', data, pe+4)[0] != 0xaa64 or
        struct.unpack_from('<H', data, pe+24+68)[0] != (11 if fv else 10)):
        raise ValueError('unexpected EFI output ABI')
    sources = ['ResidentLoader.c', 'StackProbe.S', 'Nx769jXnup.h', 'Nx769jMachO.h', 'Nx769jBootArgs.h', 'Nx769jAdt.h', 'Nx769jMemoryPlan.h', 'Nx769jPayloadMap.h']
    if split and getattr(args, 'release_cpu0', False):
        sources += ['Nx769jLoaderMemory.h', 'Nx769jLoaderProgress.h']
    if xnu_entry: sources += ['Nx769jEnter.S', 'Nx769jClock.h', 'Nx769jRemoteMap.h']
    report = {'device':'NX769J','target':'ios-27.0.1-24A446','artifact_role':'resident-loader-prototype',
        'diagnostic':args.diagnostic,'qemu_test':args.qemu_test,'runtime_qualified':False,
        'production_xnu_entry_supported':False,'xnu_entry_enabled':xnu_entry,
        'handoff_mode':'one-way-kernel-entry' if xnu_entry else 'diagnostic-only',
        'resident_return_supported':False,'sha256':hashlib.sha256(data).hexdigest(),
        'bytes':len(data),'commands':commands+[link],
        'sources':{name:hashlib.sha256((ROOT/'firmware/xnup'/name).read_bytes()).hexdigest() for name in sources}}
    if resident:
        report.update(artifact_role='resident-cross-core-compile',handoff_mode='CPU0 EFI, CPU1 CDC, CPU2 XNU',
            fan_auto=fan_auto, observer_sha256=hashlib.sha256(observer).hexdigest(),
            binding_sha256=hashlib.sha256((resident/'ResidentBinding.h').read_bytes()).hexdigest())
        if getattr(args,'release_cpu0',False):
            report.update(cpu0_release_requested=True,panel_owner='XNU before CPU2_ON',handoff_mode='CPU0 PSCI OFF, CPU1 CDC, CPU2 XNU')
        for f in [ROOT/'firmware/xnup/Nx769jResidentService.h',ROOT/'firmware/xnup/Nx769jLoaderCrc.h',
                  ROOT/'package/drivers/Nx769jResident.h',
                  ROOT/'package/usb/Nx769jBootLog.h',ROOT/'package/usb/Nx769jEarlyConsole.h',
                  ROOT/'package/usb/Nx769jObserverUsb.h',
                  ROOT/'firmware/early-cdc/Handoff.h',ROOT/'firmware/early-cdc/Observer.c',
                  ROOT/'package/usb/Nx769jEdl.c',ROOT/'package/usb/Nx769jEdl.h',
                  args.console_source/'iso_font.c']:
            report['sources'][f.name]=hashlib.sha256(f.read_bytes()).hexdigest()
    if fv:
        report['artifact_role']='resident-fv-protocol'
        report['payload_source']='vendor_boot_a' if split else 'boot_a'
        if split:
            layout=ROOT/'firmware/Platforms/ZTE/nx769jPkg/Include/Nx769jBootLayout.h'
            report['sources'][layout.name]=hashlib.sha256(layout.read_bytes()).hexdigest()
        report['sources']['UniXNULoader.h']=hashlib.sha256((fv/'package/UniXNUPkg/Include/Protocol/UniXNULoader.h').read_bytes()).hexdigest()
    (args.out/'loader.json').write_text(json.dumps(report,indent=2)+'\n')
    print(f'NX769J resident EFI prototype {efi} sha256={report["sha256"]}')
    return report


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--mu', type=Path, required=True)
    cli.add_argument('--out', type=Path, required=True)
    cli.add_argument('--clang', default='clang')
    cli.add_argument('--linker', default='lld-link')
    cli.add_argument('--release-cpu0',action='store_true',help='power off CPU0 after the native UFS resident handoff')
    cli.add_argument('--resident-input',type=Path,help='prepared resident input directory with kernel binding')
    cli.add_argument('--vendor-xnup',action='store_true',help='read raw XNUP from the ABL vendor ramdisk')
    cli.add_argument('--fv-core',type=Path,help='Build a UniXNU loader protocol driver for the boot firmware volume')
    cli.add_argument('--console-source',type=Path,help='staged XNU osfmk/console directory')
    cli.add_argument('--diagnostic', action='store_true', help='enable explicitly tagged relocation-free diagnostic entry')
    cli.add_argument('--xnu-entry', action='store_true', help='enable experimental one-way EL1 entry into self-relocating XNU; no resident return or root-volume handoff')
    cli.add_argument('--qemu-test', action='store_true', help='shutdown QEMU firmware after logging the result')
    args=cli.parse_args()
    if args.resident_input and not args.console_source:cli.error('resident mode requires --console-source')
    try: build(args)
    except (ValueError, OSError) as error: cli.error(str(error))
