#!/usr/bin/env python3
"""Stage 24A446 WFI support and the Resident-only logical CPU0 change."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[1]
ARMCPU_3C8744FC = '96300386eca49befa23fb8690e7adf7b0c4469a8283716155a45aa1a658fb842'


def resident_idle(source):
    """Stage WFI for the kernel without the optional PSCI idle provider."""
    if 'arm64_platform_idle_enter_hook' not in source:
        return source
    if hashlib.sha256(source.encode()).hexdigest() != ARMCPU_3C8744FC:
        raise ValueError('Review the ArmCpu idle installation and resume hooks')
    # This kernel has the separate platform sleep hook. Its ordinary idle
    # path has no CPU_SUSPEND entry/resume pair or Sheng panel provider.
    # arm64e ld64 still needs a definition for each optional weak import.
    for start, end in (
        ('extern "C" boolean_t (*arm64_platform_idle_enter_hook)', 'extern "C" void ml_arm_sleep'),
        ('static bool gPsciIdleHvc = false;', 'static volatile uint32_t gPsciIdleMode'),
        ('  static boolean_t psciIdleEnter (', '  static void psciIdleResume ('),
        ('    unsigned psciIdle = 0;', '\n  }\n  cpuName = OSSymbol::'),
        ('boolean_t ArmCpu::psciIdleEnter (', 'void ArmCpu::psciIdleResume ('),
    ):
        first = source.index(start)
        source = source[:first] + source[source.index(end, first):]
    return source

def adapt(source):
    source = resident_idle(source)
    anchor='  for (unsigned id = 1; id < ARMCPU_SMP_SLOTS; id++) {\n'
    if source.count(anchor)!=1:
        raise ValueError('ArmCpu pending queue interface changed')
    return source.replace(anchor,
        '  for (unsigned id = 0; id < ARMCPU_SMP_SLOTS; id++) {\n'
        '    if (id == static_cast<unsigned>(ml_get_boot_cpu_number())) continue;\n')

def build(tree, *, idle_only=False):
    tree=tree.resolve()
    irq=os.environ.get('NX769J_GPU_IRQ','0')
    private=os.environ.get('NX769J_CPU_OUT')
    if irq not in ('0','1') or bool(private)!=(irq=='1') or (idle_only and private):
        raise ValueError('NX769J_GPU_IRQ requires a fresh paired NX769J_CPU_OUT')
    if private and (os.environ.get('NX769J_METAL_PROFILE')!='mainline' or
                    os.environ.get('UNIXNU_IPSW_BUILD')!='24A446' or
                    os.environ.get('NX769J_ORDERLY_EDL')!='1' or
                    os.environ.get('XNU_RESIDENT_IO')!='1'):
        raise ValueError('CP IRQ requires 24A446 Resident mainline with orderly shutdown')
    directory_name = 'native-fileset-cpu' if idle_only else 'native-resident-cpu'
    work=Path(private).resolve() if private else tree/'build'/directory_name
    if private and (work.is_relative_to(tree) or work.name!='irq-cpu'):
        raise ValueError('CPU output must be the isolated candidate irq-cpu directory')
    work.mkdir(parents=True,exist_ok=not private)
    recipe=tree/'build/armcpu/compile-command.json'
    command=json.loads(recipe.read_text())
    source=tree/'drivers/ArmCpu/ArmCpu.cpp'
    original=source.read_text()
    staged=work/'ArmCpu.cpp'
    if (os.environ.get('NX769J_METAL_PROFILE') == 'mainline' and
            hashlib.sha256(original.encode()).hexdigest() != ARMCPU_3C8744FC):
        raise ValueError('Mainline Resident requires the checked ArmCpu revision')
    staged.write_text(resident_idle(original) if idle_only else adapt(original))
    if private:
        patch=(ROOT/'package/cpu/Nx769jGpuSpi.patch').read_bytes()
        if hashlib.sha256(patch).hexdigest()!='4cc78910f61046c0f2e9b0e49503beb3db2f9ecc81e7a92dc9b3ca741bc805b8':
            raise ValueError('Unreviewed CP interrupt route')
        subprocess.run(['patch','-p1','--batch','--forward','--fuzz=0','--quiet'],
                       input=patch,cwd=work,check=True)
        if hashlib.sha256(staged.read_bytes()).hexdigest()!='2364a00b7cffb9876acf142aa36678fad69cb411fbfa5ee13c9fca73102c0924':
            raise ValueError('Unexpected private ArmCpu source')
    obj=work/'ArmCpu.o'
    require_source=sum(str(source)==arg for arg in command)
    if require_source!=1 or '-o' not in command:
        raise ValueError('ArmCpu compile record interface changed')
    command=[str(staged) if arg==str(source) else arg for arg in command]
    command[command.index('-o')+1]=str(obj)
    command+=['-I',str(source.parent),'-Wno-missing-designated-field-initializers','-Wno-unused-but-set-global']
    context=tree/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
    directory=json.loads(context.read_text().strip().rstrip(','))['directory']
    subprocess.run(command,cwd=directory,check=True)
    archive=work/'libArmCpu.a'
    if archive.exists():archive.unlink()
    subprocess.run(['llvm-ar','--format=darwin','rcsD',str(archive),str(obj)],check=True)
    target=tree/'build/armcpu/libArmCpu.a'
    backup=target.with_suffix('.a.before-fileset' if idle_only else '.a.before-resident')
    if not private:
        if not backup.exists():shutil.copy2(target,backup)
        shutil.copy2(archive,target)
    report={'source':str(source),'source_sha256':hashlib.sha256(original.encode()).hexdigest(),
        'staged_sha256':hashlib.sha256(staged.read_bytes()).hexdigest(),
        'archive_sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'command':command,
        'directory':directory,'purpose':'admit pending logical CPU0 when the boot CPU is logical CPU1'}
    if idle_only:
        report['purpose']='WFI for 24A446 fileset without PSCI idle hooks. Keep the original CPU queue.'
    if private:
        report.update(cp_irq=True,irq_patch_sha256=hashlib.sha256(patch).hexdigest(),
                      purpose='Logical CPU0 and the exclusive masked A750 CP route')
    (work/'record.json').write_text(json.dumps(report,indent=2)+'\n')
    print('Fileset ArmCpu' if idle_only else 'Resident ArmCpu',report['archive_sha256'])

if __name__=='__main__':
    if os.environ.get('XNU_RESIDENT_IO')=='1':
        build(Path(os.environ.get('NX769J_CPU_TREE') or os.environ.get('NX769J_DISPLAY_TREE') or Path.cwd()))
    elif (os.environ.get('UNIXNU_IPSW_BUILD')=='24A446' and
          os.environ.get('UNIXNU_XNU_VERSION')=='12377.121.6' and
          os.environ.get('XNU_KERNEL_CHAINED_FIXUPS')=='1'):
        build(Path.cwd(), idle_only=True)
