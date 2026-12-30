# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compile an isolated TB driver plus the NX 24A446 Resident platform layer."""
import concurrent.futures, hashlib, json, os, re, runpy, shutil, subprocess, tomllib
from pathlib import Path
import view
from view import digest
def git(repo,*args):
    return subprocess.check_output(['git','-C',repo,*args])
def write(path,data):
    path.write_text(json.dumps(data,indent=2,sort_keys=True)+'\n')
def paths(entries):
    return {str(p):digest(p) for p in entries}
def overlay(a):
    folder=a.out/'adreno740'
    applied=[]
    if not a.overlay:return applied
    if not a.overlay.is_dir():raise ValueError('Overlay directory missing')
    for patch in sorted(a.overlay.glob('*.patch')):
        changes=patch.read_text()
        names=re.findall(r'^(?:\+\+\+|---) [ab]/([^\t\n ]+)',changes,re.M)
        if not names or any(not re.fullmatch(r'[A-Za-z0-9_.-]+\.(?:h|cpp|inc)',name) for name in names):
            raise ValueError('Overlay must target Adreno740 source files')
        p=subprocess.run(['patch','--batch','--forward','--fuzz=0','-p1'],input=changes,text=True,
                         cwd=folder,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        if p.returncode or re.search(r'\bfuzz\b|\boffset\b',p.stdout):
            raise ValueError(str(patch)+'\n'+p.stdout)
        applied.append(dict(file=patch.name,sha256=digest(patch)))
    return applied
def native_api(a):
    os.environ.update(UNIXNU_DEVICE=str(a.device),NX769J_GPU_TREE=str(a.tree),NX769J_GPU_OUT=str(a.out))
    api=runpy.run_path(str(a.device/'scripts/build-nx769j-gpu.py'))
    if api['TRIPLE']!='arm64e-apple-ios27.0' or api['IOS_VERSION']!='27.0':
        raise ValueError('Expected arm64e and iOS 27.0')
    for key,val in dict(UNIXNU_IPSW_BUILD='24A446',NX769J_GPU_IRQ='1',NX769J_ORDERLY_EDL='1',
                         NX769J_GOP_CLIENT_CLOSE='1',XNU_RESIDENT_IO='1',NX769J_METAL_PROFILE='mainline',
                         NX769J_GPU_RUNNABLE='1',NX769J_GPU_WRITER='1').items():
        if os.environ.get(key)!=val:raise ValueError('Missing environment: '+key)
    return api
def setup_board(a,api,rec):
    out=a.out
    soc=api['local_soc_source']()
    pin=tomllib.loads((a.device/'unixnu.lock').read_text())['source']['sm8650']['commit']
    if not soc or git(soc,'rev-parse','HEAD').decode().strip()!=pin:raise ValueError('NX SoC pin mismatch')
    gpu=(soc/'dts/sm8650.dtsi').read_text().split('gpu: gpu@3d00000 {',1)[1].split('};',1)[0]
    node=(a.device/'dts/nx769j.dts').read_text().split('&gpu {',1)[1].split('};',1)[0]
    if ('interrupts = <0 300 4 0>;' not in gpu or 'qcom,adreno-43051401' not in gpu or
        'qcom,chipid = <0x43051401>;' not in node or 'interrupt' in node):
        raise ValueError('Expected NX A750 and SPI 300 level-high')
    rec['soc']=pin
    fw=json.loads(git(a.tb,'show',rec['tb']+':upstream.lock.json'))['unixnu']['commit']
    rec['framework']=fw
    for key,(location,commit) in rec['pins'].items():
        gitlink=git(api['UNIXNU'],'rev-parse',fw+':'+location).decode().strip()
        if key=='adreno740':
            rec['framework_adreno']=gitlink
            if "ADRENO740_COMMIT = '"+commit+"'" not in (a.tb/'scripts/build-tb710fu-a750.py').read_text():
                raise ValueError('Adreno override pin mismatch')
        elif gitlink!=commit:raise ValueError('TB gitlink mismatch: '+key)
    pins=api['check_inputs']()
    api['GEN'].mkdir()
    rec['chip_id']=hex(api['CHIP_ID'])
    rec['gmu_fw_chip_id']=hex(api['gmu_source'](pins))
    opp=api['votes_source']()
    rec['gpu_opps'],rec['gmu_opps']=opp['gpu'],opp['gmu']
    api['firmware_source']()
    rec['firmware']=view.FW
    rec['nx_sources']=view.NX
    rec['overlays']=overlay(a)
    if a.overlay:
        rec['overlay_inputs']=paths(p for p in a.overlay.iterdir() if p.suffix in ('.h','.inc','.cpp','.patch'))
        if not rec['overlays'] or rec['overlays'][0]['file']!='0001-nx769j-resident.patch':
            raise ValueError('Missing primary Resident overlay')
    pkg=api['PACKAGE']
    rec['irq']=paths([pkg/'Nx769jCpIrq.inc',pkg/'Nx769jTb710Irq.inc'])
    rec['macro_environment']={k:v for k,v in os.environ.items() if k.startswith('NX769J_') and v in ('0','1')}
    if a.hooks:
        rec['bridge_inputs']=paths([a.hooks/'apply_power.py',a.hooks/'Tb710fuBridge.cpp'])
    nx=view.stage(a,pins)
    # The same firmware kit commit is used for both HFI layouts. The CPU-side
    # layout must match NX GMU startup, and remains unmodified in the live kit.
    (nx/'AdrenoHfi.c').write_bytes(git(api['UNIXNU']/'kits/AdrenoFirmware','show',rec['pins']['fw'][1]+':AdrenoHfi.c'))
    if digest(nx/'AdrenoHfi.c')!=rec['views']['AdrenoHfi.c']['before']:raise ValueError('Unexpected HFI')
    if a.nx_smmu:
        smmu,receipt=api['smmu_sources'](api['UNIXNU'],out,pins)
        if not receipt:raise ValueError('--nx-smmu requires NX769J_GPU_SMMU_SAME_LIST=1')
        rec['active_smmu']=receipt
        kit=api['UNIXNU']/'kits/ArmSmmu4K'
    else:
        smmu=[out/s for s in rec['units'] if s.startswith('smmu/')]
        kit=out/'smmu'
        rec['active_smmu']=dict(revision=rec['pins']['smmu'][1])
    soc=soc/'kits/Sm8650Platform'
    adreno=out/'adreno740'
    includes=[nx,api['GEN'],pkg,soc,kit,out/'fw',out/'pm4',adreno,out/'package/Tb710fuA750']
    includes.extend([out/'package',a.device/'package/drivers'])
    sources=smmu+[out/s for s in rec['units'] if s.startswith(('adreno740/','fw/','pm4/')) and s!='fw/AdrenoHfi.c']
    sources+=[nx/'AdrenoHfi.c',soc/'ShengGmu.c',soc/'ShengGmuCommandDb.c',pkg/'ShengGmuVotes.c',
              api['GEN']/'NX769JGpuFirmware.c',adreno/'NativeAdrenoGmuContext.cpp',adreno/'NativeAdrenoGmuMemory.cpp',
              nx/'GpuPower.cpp', nx/'Tb710fuA750Driver.cpp',nx/'GpuPublish.cpp',pkg/'GpuKernelStubs.cpp',pkg/'Nx769jGpuRunnable.c']
    for folder in (a.overlay,a.hooks):
        if not folder:continue
        includes.append(folder)
        sources.extend([folder/'Tb710fuBridge.cpp'] if folder==a.hooks else sorted(folder.glob('*.cpp')))
    if len(set(f.stem for f in sources))!=len(sources):raise ValueError('Duplicate object name')
    rec['active_inputs']=paths(sources)
    rec['adreno_inputs']=paths(f for f in adreno.glob('*') if f.suffix in ('.h','.cpp','.inc'))
    return sources,includes

def compile_objects(a,scope,api,rec,sources,includes):
    out=a.out
    scope['TARGET']=api['TRIPLE']
    reference=out/'reference'
    reference.mkdir()
    records={k:json.loads(api[k].read_text().strip().rstrip(',')) for k in ('C_RECIPE','CXX_RECIPE','THREAD_RECIPE')}
    if 'MACH_KERNEL_PRIVATE' not in records['THREAD_RECIPE']['arguments']:raise ValueError('Bad runnable recipe')
    # Compile the historical HFI + SMMU as reference-only. No ZAP from a
    # tablet, no addon parser and no second register owner enter the archive.
    verify=[out/'fw/AdrenoHfi.c']
    if a.nx_smmu:verify.extend(out/s for s in rec['units'] if s.startswith('smmu/'))
    commands={}
    def worker(arg):
        src,ref=arg
        cxx=src.suffix=='.cpp'
        recipe=records['THREAD_RECIPE' if src.name=='Nx769jGpuRunnable.c' else 'CXX_RECIPE' if cxx else 'C_RECIPE']
        dst=(reference if ref else out)/(src.stem+('.o' if cxx else '.c.o'))
        if ref:
            inc=[scope[k] for k in ('pkg','smmu','fw_kit','pm4','adreno')]+[a.tree/'.cache/xnu-work/osfmk']
            cmd=scope['build_compile_cmd'](recipe,src,dst,inc,[],cxx)
        else:
            rec0=api['compile_command'](recipe,src,dst,[],cxx)
            flags=[i for i in rec0 if i.startswith('-DNX769J_')]
            flags+=['-DNX769J_GOP_CLIENT_CLOSE=1','-DNX769J_TB_STACK=1','-Wno-unused-variable',
                    '-Wno-unused-but-set-variable','-Wno-format','-Wno-implicit-fallthrough',
                    '-Wno-unused-private-field','-Wno-shadow','-Wno-vla-cxx-extension']
            if a.hooks:flags+=['-DNX769J_TB_BRIDGE=1']
            if src.name in ('NativeAdrenoSubmit.cpp','Tb710fuA750Driver.cpp'):flags+=['-Wframe-larger-than=2048']
            if src.name=='Nx769jGpuRunnable.c':flags+=['-mgeneral-regs-only']
            inc=includes+[a.tree/'.cache/xnu-work/osfmk', a.tree/'.cache/xnu-work/libkern']
            cmd=scope['build_compile_cmd'](recipe,src,dst,inc,flags,cxx)
            if '-DNX769J_GPU_MAINLINE=1' not in cmd or '-DNX769J_GPU_IRQ=1' not in cmd:
                raise ValueError('Missing NX macros')
        if '-MF' in cmd or '-MJ' in cmd or '-MD' in cmd or cmd[cmd.index('-o')+1]!=str(dst):
            raise ValueError('Unexpected recipe output')
        commands[str(dst.relative_to(out))]={'directory':recipe['directory'],'arguments':cmd}
        p=subprocess.run(cmd,cwd=recipe['directory'],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        dst.with_suffix('.log').write_text(p.stdout)
        if p.returncode:return None,src.name+'\n'+p.stdout[-1800:]
        api['check_object'](dst.read_bytes(),src.name)
        return dst,None
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1,min(a.jobs,12))) as pool:
        results=list(pool.map(worker,[(s,False) for s in sources]+[(s,True) for s in verify]))
    write(out/'commands.json',commands)
    failures=[err for _,err in results if err]
    if failures:raise SystemExit('\n'.join(failures))
    objects=[f for f,_ in results[:len(sources)]]
    rec['reference_objects']=paths(f for f,_ in results[len(sources):])
    rec['object_hashes']=paths(objects)
    rec['objects']=[p.name for p in objects]
    rec['commands_sha256']=digest(out/'commands.json')
    if a.overlay and paths(Path(f) for f in rec['overlay_inputs'])!=rec['overlay_inputs']:raise ValueError('Overlay changed')
    if a.hooks and paths(Path(f) for f in rec['bridge_inputs'])!=rec['bridge_inputs']:raise ValueError('Bridge changed')
    if paths(Path(f) for f in rec['irq'])!=rec['irq']:raise ValueError('IRQ changed')
    if paths(sources)!=rec['active_inputs']:raise ValueError('Input changed during compilation')
    return objects

def symbols(path,flags):
    return set(subprocess.check_output(['llvm-nm',flags,path],text=True).splitlines())
def link(a,api,rec,objects):
    out=a.out
    parts=out/'libNX769JGpu.parts.a'
    combined=out/'NX769JGpu.combined.o'
    archive=out/'libNX769JGpu.a'
    subprocess.run(['llvm-ar','--format=darwin','rcsD',parts,*objects],check=True)
    subprocess.run(['xcrun','ld','-r','-arch','arm64e','-platform_version','ios','27.0','27.0','-all_load',
                    '-rename_section','__DATA','__const','__DATA','__gpu_const','-o',combined,parts],check=True)
    api['check_object'](combined.read_bytes(),combined.name)
    subprocess.run(['llvm-ar','--format=darwin','rcsD',archive,combined],check=True)
    defined=symbols(combined,'-jgU')
    undefined=symbols(combined,'-ju')
    required={'_tb710fu_a750_start','_tb710fu_a750_prepare_firmware','_native_adreno_publish'}
    required.update('_nx769j_resident_gpu_'+n for n in ['probe','power','smmu','firmware','command','publish','vote_start','vote_stop'])
    if a.overlay:required.add('_nx769j_resident_gpu_drain')
    if a.hooks:
        required.update({'_nx769j_tb_vote_receipt','_nx769j_tb_latch','_tb710fu_interaction_started',
                         '_tb710fu_backlight_is_off','_tb710fu_power_mode','_tb710fu_touch_last_mach','_tb710fu_governor_wait'})
        if '_nx769j_last_touch_abs' not in undefined or '_nx769j_last_touch_abs' in defined:
            raise ValueError('Touch must bind to the external Goodix provider')
    if required-defined:raise ValueError('Missing driver hooks '+str(required-defined))
    if any('armcpu_spi_attach' in s or 'tb710fuScmCall' in s for s in defined|undefined):
        raise ValueError('Tablet power or SPI owner linked')
    rec['required']=sorted(required)
    rec['undefined']=sorted(undefined)
    rec['archive']=paths([combined,archive])
    rec['adreno740_abi_sha256']=digest(out/'adreno740/NativeAdrenoABI.h')
    rec['adreno740_revision']=rec['pins']['adreno740'][1]
    rec['target']=api['TRIPLE']
    rec['kernel']=None
    unresolved=set()
    if a.kernel:
        rec['kernel']={'path':str(a.kernel),'sha256':digest(a.kernel)}
        unresolved=undefined-symbols(a.kernel,'-jU')
        if a.cpu:
            api['check_object'](a.cpu.read_bytes(),a.cpu.name)
            cpu=symbols(a.cpu,'-jgU')
            line={'_nx769j_gpu_spi_'+n for n in ('here','quiet','claim','mask')}
            if not line<=cpu or not line<=undefined:raise ValueError('Unpaired CPU0 IRQ hooks')
            rec['cpu_pair']=dict(path=str(a.cpu),sha256=digest(a.cpu),required=sorted(line))
            unresolved-=line
        rec['kernel']['unresolved']=sorted(unresolved)
    rec['qualified_for_pair_check']=bool(a.overlay and a.hooks and a.cpu and a.kernel and not unresolved)
    if a.overlay:
        compatibility(a,api,rec,archive,defined,undefined)
    write(out/'gpu-build.json',rec)
    print(len(objects),'arm64e units',len(defined),'exports',len(undefined),'external references',len(unresolved),'unresolved',flush=True)
    if unresolved:raise SystemExit('Missing kernel symbols '+str(sorted(unresolved)))
def build(a,scope,rec):
    api=native_api(a)
    sources,includes=setup_board(a,api,rec)
    write(a.out/'inputs.json',rec)
    objects=compile_objects(a,scope,api,rec,sources,includes)
    link(a,api,rec,objects)


def compatibility(a,api,rec,archive,defined,undefined):
    """Emit only observed fields and keep the overlay distinct from mainline."""
    out=a.out
    pkg=api['PACKAGE']
    src=out/'adreno740'
    def has(unit,value):
        return value in (src/('NativeAdreno'+unit)).read_text()
    commands=json.loads((out/'commands.json').read_bytes())
    def flag(name,unit='NativeAdrenoPublish.o'):
        return '-DNX769J_'+name+'=1' in commands[unit]['arguments']
    for module,marker in (('Publish.cpp','nx769j_tb710_seal('),('Submit.cpp','tb710fu_dpu_ubwc_note_gpu_write('),
                          ('Memory.cpp','nx769j_tb710_pages('),('UserClient.cpp','nx769j_tb710_metadata('),
                          ('Vm.h','uint64_t nx_companion_pa;'),('Publish.cpp','nx_irq::install();'),
                          ('Publish.cpp','#include "Nx769jGpuDrain.inc"'),
                          ('Publish.cpp','#include "Nx769jCaReadback.h"')):
        if not has(module,marker):raise ValueError('Missing active marker: '+marker)
    if len([s for s in undefined if s.startswith('_nx769j_gpu_spi_')])!=4:
        raise ValueError('Missing NX IRQ bindings')
    if '_nx769j_resident_gpu_drain' not in defined or '_native_adreno_scanout_writer' not in defined:
        raise ValueError('Missing drain or writer')
    abi=rec['adreno740_abi_sha256']
    if abi!='94c04889d1a1659311a8e0775e7a5ed8b2adfdcf590e7aff54f5da59c5df4584' or not has('ABI.h','NativeAdrenoAbiVersion = 2'):
        raise ValueError('Unexpected TB kernel ABI')
    if not all(flag(n) for n in ('CA_MESSAGES','CA_CLOCK','GOP_CLIENT_CLOSE','ORDERLY_EDL','GPU_IRQ','RESIDENT_IO','GPU_MAINLINE')):
        raise ValueError('Unpaired Resident configuration')
    if a.nx_smmu:
        receipt=rec['active_smmu']
        if digest(out/receipt['path'])!=receipt['output_sha256']:raise ValueError('SMMU changed')
        receipt['object_sha256']=digest(out/'ArmSmmu4KLive.c.o')
    rec.update(tb_stack=1,tb_commit=rec['tb'],core=rec['adreno740_revision'],kernel_abi=2,kernel_abi_sha256=abi,
               tb_overlay_sha256=rec['overlays'][0]['sha256'],adreno740_patches=rec['overlays'],
               tb_bridge=bool(a.hooks),tb_driver_sha256=digest(out/'nx/Tb710fuA750Driver.cpp'),
               tb_driver_object_sha256=digest(out/'Tb710fuA750Driver.o'),
               metal_profile='mainline',cp_irq=True,cp_irq_intid=332,cp_irq_archive_sha256=digest(archive),
               cp_irq_source_sha256=digest(pkg/'Nx769jCpIrq.inc'),tb_irq_source_sha256=digest(pkg/'Nx769jTb710Irq.inc'),
               tb_ubwc='_nx769j_tb710_seal' in defined,writer_report='_native_adreno_scanout_writer' in defined,
               runnable=flag('GPU_RUNNABLE') and 'Nx769jGpuRunnable.c.o' in rec['objects'],
               ca_messages=flag('CA_MESSAGES'),ca_clock=flag('CA_CLOCK'),ca_format=2,orderly_edl=flag('ORDERLY_EDL'),
               presenter_task=flag('GOP_CLIENT_CLOSE') and has('Publish.cpp','#define NX769J_PRESENTER_TASK 1'),
               smmu_same_list=rec['active_smmu'] if a.nx_smmu else None,
               cache_unroll=False,cache_ranges=False,prepared_runs=False,bo_prefix=False,poll_backoff=False,
               clock_audit=api['resident_gpu_option']('NX769J_GPU_CLOCK_AUDIT'),
               wc_walk_gate=has('Vm.cpp','if(!may_reassert_wc_)return kIOReturnSuccess;'),
               civac32=has('Cpu.cpp','group=Op==NativeAdrenoCleanInvalidate ? 32u : 8u'),
               civac_trace=flag('GPU_CLEAN_TRACE') and has('Cpu.cpp','nx769j_gpu_import_write('),
               mainline_lines8=flag('GPU_LINES8'),ca_note=flag('CA_NOTE'),touch_cooling=flag('FAN_TOUCH','GpuPower.o'))
    for key in ('cp_rate','free_spans','free_trace','free_phases','system_spans','job_phases','private_bo',
                'private_retire','clean_groups','clean_trace','civac_groups','import_alias','alias_proof'):
        rec[key]=flag('GPU_'+key.upper())
    for key,unit,marker in [('cp_rate','Ring.cpp','NativeAdrenoRing::submitClock('),
                            ('free_spans','Memory.cpp','NativeAdrenoDeferredFree::discard('),
                            ('free_phases','Vm.cpp','NativeAdrenoVm::unmapTimed('),
                            ('system_spans','Memory.cpp','NativeAdrenoSpanOffer::~'),
                            ('clean_groups','Cpu.cpp','kReadCleanSlots='),
                            ('alias_proof','Vm.cpp','NativeAdrenoVm::resolveAndPublish(')]:
        if rec[key]!=has(unit,marker):raise ValueError('Unexpected TB overlay marker '+key)
    rec['tb_tools']=paths(Path(__file__).resolve().parent/name for name in ('build.py','compile_tb.py','view.py','TbResident.h'))

