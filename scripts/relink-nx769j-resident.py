#!/usr/bin/env python3
"""Relink existing exact XNU objects and current archives into a new output."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--tree',type=Path,required=True)
p.add_argument('--out',type=Path,required=True)
p.add_argument('--ufs-build',type=Path,help='isolated resident storage, APFS and driver archives')
p.add_argument('--candidate', type=Path,
               help='24A446 resident object receipt and matching per-candidate archives')
p.add_argument('--ram-block',type=Path,help='resident NativeRamBlock archive (Data overlay experiment)')
a=p.parse_args()
t=a.tree.resolve();obj=t/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
a.out.mkdir(parents=True,exist_ok=False)
ld=shlex.split((obj/'.LDFLAGS').read_text().strip('\0').strip())
ld=[('-fuse-ld='+str(Path(ld[0]).with_name('ld'))) if x=='-fuse-ld=' else x for x in ld]
archives=shlex.split((obj/'mach.development.bcm2837.link/mach.development.bcm2837.linkarchives').read_text())
listing='link.filelist'
if os.environ.get('NX769J_GPU_IRQ','0') not in ('0','1'):
    raise ValueError('NX769J_GPU_IRQ must be 0 or 1')
irq = os.environ.get('NX769J_GPU_IRQ') == '1'
stack = os.environ.get('NX769J_TB_STACK','0')
if stack not in ('0','1') or (stack=='1' and not irq):
    raise ValueError('TB710FU requires its own Resident CPU route')
tb = stack == '1'
if irq and not a.candidate:
    raise ValueError('CP IRQ requires a complete candidate')
if a.candidate:
    root=a.candidate.resolve()
    if a.ram_block or (a.ufs_build and a.ufs_build.resolve()!=root/'ufs'):
        raise ValueError('The complete candidate must use its own storage archives')
    builder=runpy.run_path(str(Path(__file__).with_name('build-nx769j-resident-objects.py')))
    listing=str(builder['verify'](t,root))
    a.ufs_build=builder['verify_storage'](root)
    # Check both sides of the optional timing interface. A private mach_msg
    # with no caller would otherwise link quietly and pay for a dead probe.
    private = json.loads((root/'resident-objects.json').read_bytes())
    timed = 'ca_messages' in private
    clock = 'ca_clock' in private
    gpu_record = root/'gpu/gpu-build.json'
    if timed or gpu_record.is_file():
        gpu = json.loads(gpu_record.read_bytes())
        if (gpu.get('tb_stack') == 1) != tb:
            raise ValueError('Unpaired A750 stack selection')
        if tb:
            import nx769j_nativemetal_mainline as nm
            board = Path(__file__).resolve().parents[1]
            plug = nm.identity(nm.pins())
            gpu_dir = root/'gpu'
            driver = gpu_dir/'nx/Tb710fuA750Driver.cpp'
            overlay = board/'package/gpu/tb710fu/overlay/0001-nx769j-resident.patch'
            if (gpu.get('tb_commit') != 'bf1f2570c52d35c55e71b088f0ab0604bdd43ba5' or
                    gpu.get('tb_bridge') is not True or gpu.get('qualified_for_pair_check') is not True or
                    gpu.get('tb_overlay_sha256') != builder['digest'](overlay) or
                    gpu['adreno740_patches'] != [dict(file=overlay.name,sha256=builder['digest'](overlay))] or
                    gpu['adreno740_revision'] != plug['adreno740_revision'] or
                    gpu['adreno740_abi_sha256'] != plug['kernel_abi_sha256'] or
                    builder['digest'](gpu_dir/'adreno740/NativeAdrenoABI.h') != plug['kernel_abi_sha256'] or
                    builder['digest'](driver) != gpu['tb_driver_sha256'] or
                    builder['digest'](gpu_dir/'Tb710fuA750Driver.o') != gpu['tb_driver_object_sha256']):
                raise ValueError('Unverified A750 driver or mismatched signed frontend')
            for key in ('tb_tools','active_inputs','object_hashes'):
                if not gpu.get(key) or any(builder['digest'](Path(f)) != h for f,h in gpu[key].items()):
                    raise ValueError('Stale TB710FU '+key)
        if gpu.get('ca_messages', False) is not timed or (timed and gpu.get('runnable') is not True):
            raise ValueError('Unpaired CA message timing receipts')
        if (gpu.get('ca_clock', False) is not clock or (clock and not timed) or
                (timed and gpu.get('ca_format') != private['ca_messages'].get('version'))):
            raise ValueError('Mismatched guest timer or IPC timing versions')
        if timed:
            imports = subprocess.check_output(['llvm-nm', '-ju', root/'gpu/libNX769JGpu.a'],
                                              text=True).splitlines()
            if any(imports.count(hook) != 1 for hook in builder['CA']['EXPORTS']):
                raise ValueError('Missing or repeated CA timing caller')
            if any(imports.count(s) != int(clock) for s in (
                    '_nx769j_clock_open', '_nx769j_clock_close', '_nx769j_clock_stop')):
                raise ValueError('Unpaired critical timer methods')
    cpu_dir = root/'irq-cpu'
    gpu_arc = root/'gpu/libNX769JGpu.a'
    if ((cpu_dir.exists() or cpu_dir.is_symlink()) != irq or
            (gpu_record.is_file() and gpu.get('cp_irq',False) is not irq)):
        raise ValueError('Unpaired CP IRQ options')
    hooks = ('_nx769j_gpu_spi_claim','_nx769j_gpu_spi_mask',
             '_nx769j_gpu_spi_here','_nx769j_gpu_spi_quiet')
    if gpu_arc.is_file():
        uses = subprocess.check_output(['llvm-nm','-ju',gpu_arc],text=True).splitlines()
        if any(uses.count(symbol) != int(irq) for symbol in hooks):
            raise ValueError('Unexpected CP IRQ imports')
    writer = os.environ.get('NX769J_GPU_WRITER', '0')
    if writer not in ('0','1'):
        raise ValueError('Invalid display writer selection')
    writer = writer == '1'
    panel = root/'nx769j-display'
    presenter = root/'ufs/io'
    if writer or (presenter/'gop-mainline.json').is_file():
        record = json.loads((presenter/'gop-mainline.json').read_bytes())
        if ('tb_bridge' in record) != tb:
            raise ValueError('Unpaired TB710FU display callbacks')
        if tb and record['tb_bridge'] != {
                'touch':builder['digest'](board/'package/touch/GoodixTouch.cpp'),
                'touch_obj':builder['digest'](presenter/'GoodixTouch.o'),
                'presenter_obj':builder['digest'](presenter/'Nx769jResidentPresenter.o')}:
            raise ValueError('Stale input or latch hooks')
        ubwc = os.environ.get('NX769J_TB_UBWC','0') == '1'
        if (record.get('tb_ubwc',False) is not ubwc or
                (gpu_record.is_file() and gpu.get('tb_ubwc',False) is not ubwc)):
            raise ValueError('Unpaired TB710FU companion archives')
        if ubwc:
            board = Path(__file__).resolve().parents[1]
            sources = record.get('tb_sources', {})
            expected = {'Nx769jTb710Dpu.h','Nx769jTb710Pair.h','Nx769jTb710Companion.inc',
                        'Nx769jGpuPresenter.inc','Nx769jDpuSmmu.cpp','Nx769jDpuSmmu.h'}
            if (not irq or not writer or not gpu_record.is_file() or set(sources)!=expected or
                    any(builder['digest'](board/'package/display'/f)!=sources[f] for f in expected) or
                    (not tb and [p['sha256'] for p in gpu['adreno740_patches'] if p['file']=='0020-tb710-companion.patch'] !=
                    [builder['digest'](board/'patches/drivers/Adreno740/main-9bf91609/0020-tb710-companion.patch')])):
                raise ValueError('Incomplete or stale UBWC pairing')
        if record.get('writer_report', False) is not writer or (writer and not gpu_record.is_file()) or (
                gpu_record.is_file() and gpu.get('writer_report', False) is not writer):
            raise ValueError('Unpaired writer and GPU builds')
        if writer:
            lib = presenter/'libNX769JDisplay.a'
            if (lib.resolve() != lib or record['archive_sha256'] != builder['digest'](lib) or
                    b'NX769J WRITER total=' not in lib.read_bytes() or
                    b'_nx769j_writer_fences' in gpu_arc.read_bytes()):
                raise ValueError('Unexpected display writer or retired experiment')
    if (panel/'framebuffer.json').is_file():
        record = json.loads((panel/'framebuffer.json').read_bytes())
        if record['archive_sha256'] != builder['digest'](panel/'libNX769JDisplay.a'):
            raise ValueError('Mismatched framebuffer archive')
    if irq:
        cpu_arc = cpu_dir/'libArmCpu.a'
        if not gpu_record.is_file() or any(p.resolve()!=p for p in (
                cpu_arc, cpu_dir/'record.json', cpu_dir/'ArmCpu.cpp', gpu_arc, gpu_record)):
            raise ValueError('CP IRQ needs private archives and receipts')
        cpu = json.loads((cpu_dir/'record.json').read_bytes())
        def digest(path):
            return hashlib.sha256(path.read_bytes()).hexdigest()
        board = Path(__file__).resolve().parents[1]
        if (cpu.get('cp_irq') is not True or gpu.get('cp_irq_intid') != 332 or
                gpu.get('orderly_edl') is not True or gpu.get('metal_profile') != 'mainline' or
                cpu['source_sha256'] != hashlib.sha256((t/'drivers/ArmCpu/ArmCpu.cpp').read_text().encode()).hexdigest() or
                cpu['staged_sha256'] != digest(cpu_dir/'ArmCpu.cpp') or
                cpu['irq_patch_sha256'] != digest(board/'package/cpu/Nx769jGpuSpi.patch') or
                cpu['archive_sha256'] != digest(cpu_arc) or gpu['cp_irq_archive_sha256'] != digest(gpu_arc) or
                gpu['cp_irq_source_sha256'] != digest(board/'package/gpu/Nx769jCpIrq.inc') or
                gpu.get('tb_irq_source_sha256') != digest(board/'package/gpu/Nx769jTb710Irq.inc') or
                (not tb and [r['sha256'] for r in gpu['adreno740_patches'] if r['file']=='0018-cp-irq.patch'] !=
                [digest(board/'patches/drivers/Adreno740/main-9bf91609/0018-cp-irq.patch')])):
            raise ValueError('Stale CP IRQ inputs')
        defs = subprocess.check_output(['llvm-nm','-jgU',cpu_arc],text=True).splitlines()
        if any(defs.count(symbol) != 1 for symbol in hooks):
            raise ValueError('Unpaired CP IRQ exports')
        flag = '-Wl,-force_load,'
        baseline = flag+str(t/'build/armcpu/libArmCpu.a')
        if archives.count(baseline)!=1 or sum(arg.endswith('/libArmCpu.a') for arg in archives)!=1:
            raise ValueError('Missing or ambiguous ArmCpu archive')
        archives[archives.index(baseline)] = flag+str(cpu_arc)
    hid=runpy.run_path(str(Path(__file__).with_name('embed-nx769j-resident-hid.py')))
    ld=hid['reserve_load_commands'](ld)
    for old,new in [('nx769j-keys/libNX769JKeys.a','keys/libNX769JKeys.a'),
                    ('nx769j-gpu/libNX769JGpu.a','gpu/libNX769JGpu.a'),
                    ('apple-key-store-state/libAppleKeyStoreState.a','nx769j-keystore/libAppleKeyStoreState.a'),
                    ('nx769j-keystore/libNX769JKeyStore.a','nx769j-keystore/libNX769JKeyStore.a'),
                    ('nx769j-display/libNX769JDisplay.a','nx769j-display/libNX769JDisplay.a'),
                    ('nx769j-cdc/libNX769JCdc.a','cdc/libNX769JCdc.a')]:
        flag='-Wl,-force_load,'
        existing=flag+str(t/'build'/old)
        if archives.count(existing)!=1 or not (root/new).is_file():
            raise ValueError('missing or ambiguous candidate archive: '+old)
        archives[archives.index(existing)]=flag+str(root/new)
if a.ufs_build:
    for old,new in [('sheng-ufs/libShengUfs.a','libShengUfs.a'),
                    ('native-resident-display/libNX769JDisplay.a','io/libNX769JDisplay.a'),
                    ('resident-apfs/libNX769JApfs.a','resident-apfs/libNX769JApfs.a'),
                    ('nx769j-drivers/libNX769JDrivers.a','drivers/libNX769JDrivers.a')]:
        flag='-Wl,-force_load,'
        existing=flag+str(t/'build'/old)
        replacement=a.ufs_build.resolve()/new
        if archives.count(existing)!=1 or not replacement.is_file():
            raise ValueError('missing or ambiguous resident link input: '+old)
        archives[archives.index(existing)]=flag+str(replacement)
if a.ram_block:
    archives.append('-Wl,-force_load,'+str(a.ram_block.resolve()))
libs=[str(t/'.cache/fakeroot/usr/local/lib/kernel/libcc_kext.a'),str(t/'build/xnu/linux-profile-stubs.o')]
if ld[-2:]!=libs:raise ValueError('unexpected linker library suffix')
raw=a.out.resolve()/'mach.development.bcm2837.unstripped.noctf'
cmd=ld[:-2]+['-filelist',listing,'lastkerneldataconst.o','lastkernelconstructor.o','nonlto.o','version.o','-o',str(raw)]+libs+archives
env=dict(os.environ,DARWIN_TRIPLE='arm64e-apple-ios27.0',UNIXNU_XNU_ARCH='arm64e',UNIXNU_IOS_VERSION='27.0')
(a.out/'link.json').write_text(json.dumps(cmd,indent=2)+'\n')
subprocess.run(cmd,cwd=obj,env=env,check=True)
src=raw.with_suffix('');shutil.copyfile(raw,src)
for script in ('patch-macho-kernel-subtype.py','seal-source-crypto-kernel.py'):
    subprocess.run([sys.executable,t/'scripts'/script,src],cwd=t,env=env,check=True)
sys.path.insert(0,str(t/'scripts'))
from unixnu.kernel import stage_native
stage_native(src,a.out.resolve()/'kernel/kernel.macho')
