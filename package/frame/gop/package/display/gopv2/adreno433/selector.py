# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Select the Adreno740 physical worker after EPSS430 and the timing430 proof."""
from pathlib import Path, PurePosixPath
import runpy

HERE=Path(__file__).resolve().parent
T=runpy.run_path(str(HERE.parent/'timing430/selector.py'))
STAGE,GPU,CDC,FORCE,sha,read,EP=(T[k] for k in ('STAGE','GPU','CDC','FORCE','sha','read','EP'))
TARGET=str(STAGE/'adreno433')
BASE=T['TARGET']+'/gpu-c'
OLD=BASE+'/'+GPU
LIVE=TARGET+'/gpu-c/'+GPU
STAMP='adreno433.json'
PIN='2ade9eb4fa855e4f854259e8cca387257e26a8edfb6abc7293a4fb5d377ce28f'
RECEIPTS=(STAMP,'gpu-c/gpu-build.json','gpu-c/upstream.json')
WORKER='f4e8769b54f8a069f2a26c8118bc1913cebae97ebee09813db349a31cfb3b83c'
CORE='9bf9160945029173f2c64a688f8caed8d74927c5'
API=T['API']|{'__Z33NativeAdrenoMaintainPhysicalSpansPK24NativeAdrenoPhysicalSpanmmm26NativeAdrenoCacheOperation',
              '__ZN18NativeAdrenoMemory16publishForDeviceEmmbbj','__ZN18NativeAdrenoMemory19acquireDeviceWritesEmmj',
              '_native_adreno_gpu_interrupt','_nx769j_resident_gpu_drain'}


def need(ok,why):
    if not ok:
        raise ValueError('ADRENO433 '+str(why))


def validated(resolve,prev):
    receipt=resolve(TARGET+'/'+STAMP)
    need(sha(receipt)==PIN,'different receipt')
    r=read(receipt)
    need(set(r['required'])==API and r['adreno']==CORE and not r['device'] and
         r['parent'][OLD]==prev['products']['gpu-c/'+GPU],'timing430 parent')
    for name,h in r['sources'].items():
        need(sha(HERE/name)==h,name)
    for name,h in r['parent'].items():
        need(sha(resolve(name))==h,'parent '+name)
    for name,h in r['products'].items():
        need(sha(resolve(TARGET+'/'+name))==h,'product '+name)
    m=read(resolve(TARGET+'/gpu-c/gpu-build.json'))
    u=read(resolve(TARGET+'/gpu-c/upstream.json'))
    base=read(resolve(BASE+'/gpu-build.json'))
    need(len(prev['gpu'])==39 and prev['gpu'].keys()==r['gpu'].keys() and
         sorted(n for n,h in r['gpu'].items() if prev['gpu'][n]!=h)==r['changed'] and
         m['object_hashes']=={TARGET+'/gpu-c/'+n:h for n,h in r['gpu'].items()} and
         m['recompiled']==u['compiled']==r['compiled'] and len(u['unchanged_objects'])==25 and
         u['prior']==BASE and m['adreno740_revision']==CORE and u['one_ring'] and
         all(doc['adreno433'] and doc['epss430'] and doc['timing430'] and
             not doc['owned_civac'] and doc['official_worker']==WORKER for doc in (m,u)) and
         m['active_inputs'][TARGET+'/gpu-c/adreno740/NativeAdrenoCpu.cpp']==WORKER and
         m['cp_irq_archive_sha256']==u['gpu_sha256']==r['products']['gpu-c/'+GPU] and
         u['gpu_build_sha256']==r['products']['gpu-c/gpu-build.json'] and
         m['kernel_abi_sha256']==r['products']['gpu-c/adreno740/NativeAdrenoABI.h'] and
         all(m[k]==base[k] for k in ('objects','undefined','kernel_abi_sha256','cpu_pair','orderly_edl',
             'cp_irq_intid','private_inflight_guard','tb_commit','firmware','gmu_opps','gpu_opps')),
         'worker, ABI, CPU, IRQ or hardware drift')
    return r


def check(resolve):
    return validated(resolve,T['check'](resolve))


def pairing(meta,resolve):
    need(meta.get('timing430')==T['TARGET'],'timing430 must be selected first')
    prev,bound,epss=T['pairing'](meta,resolve)
    need(all(meta['receipts'].get(p)==h for p,h in bound.items()),'missing timing430 receipts')
    r=validated(resolve,prev)
    bound.update({TARGET+'/'+n:sha(resolve(TARGET+'/'+n)) for n in RECEIPTS})
    return r,bound,epss


def selection(command,r,archive):
    # Reject a second owner, including bare translation units and direct partial archives.
    forbidden={'libNX769JGpu.parts.a','NX769JGpu.combined.o',*r['gpu']}
    need(T['archive_args'](command,GPU)==[FORCE+archive] and
         T['archive_args'](command,CDC)==[FORCE+EP['TARGET']+'/'+EP['REL'][CDC]] and
         all(PurePosixPath(str(arg).split(',')[-1]).name not in forbidden for arg in command),
         'conflicting GPU or CDC link inputs')


def select(meta,folder,libs):
    need(str(folder)==TARGET and 'adreno433' not in meta,'unexpected or repeated selection')
    r,bound,_=pairing(meta,Path)
    result=list(libs)
    selection(result,r,OLD)
    result[result.index(FORCE+OLD)]=FORCE+LIVE
    meta['adreno433']=TARGET
    meta['receipts'].update(bound)
    return result,API


def verified(meta,link,resolve,pins,parent):
    need(meta.get('adreno433')==TARGET,'wrong stage')
    r,bound,epss=pairing(meta,resolve)
    need(all(meta['receipts'].get(n)==h for n,h in bound.items()) and
         API<=set(link['required']),'missing receipts or symbols')
    orig=EP['BASE'][GPU]+'/'+GPU
    need(parent==epss['parent'][orig]==sha(resolve(orig)),'wrong original A750')
    EP['audit_archive'](meta,link,resolve,pins,CDC,epss['parent'][EP['BASE'][CDC]+'/'+CDC])
    selection(link['command'],r,LIVE)
    need([n for n in link['archives'] if PurePosixPath(n).name==GPU]==[LIVE] and
         link['archives'].get(LIVE)==pins[GPU]==r['products']['gpu-c/'+GPU],'wrong GPU archive')
    return set(bound)


def audit_gpu(meta,link,resolve,pins,parent):
    verified(meta,link,resolve,pins,parent)
    return True


def audit(meta,link,resolve,pins):
    orig=EP['BASE'][GPU]+'/'+GPU
    return verified(meta,link,resolve,pins,sha(resolve(orig)))
