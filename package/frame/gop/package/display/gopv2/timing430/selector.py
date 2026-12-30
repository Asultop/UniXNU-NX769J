# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Select the A750 publisher after the existing EPSS430 pair."""
from pathlib import Path, PurePosixPath
import runpy

HERE=Path(__file__).resolve().parent
EP=runpy.run_path(str(HERE.parent/'epss430/selector.py'))
STAGE,GPU,CDC,FORCE,sha,read=(EP[k] for k in ('STAGE','GPU','CDC','FORCE','sha','read'))
TARGET=str(STAGE/'timing430')
STAMP='timing430.json'
PIN='05791ea893b38e7b29fee2eb48d566fbf6e9fca2d038e822b6f21370a66a0a52'
DISPLAY=str(STAGE/'runtime431/scan-c')
SCAN_PIN='18225296bf858985ac5839ebcd4d7cae2de10e2dc0d10ce04872a93b1608f87f'
SCAN_BACKEND='35532d7e55687c0fce1bb057cf10bd423bc701d1f57c12575f149fc5525c52cc'
SCAN_MEMBER='f177d49d07fe0b12af34b2901fb94fe1d438d7eee5d44d1d5c7c0b914951ceba'
CLOSED_DISPLAY=str(STAGE/'runtime432/scan-c')
CLOSED_PIN='e3170a1f5fdf1427d45f6d8160019af140b2f19c1b7adbec92e5df644b5c462f'
BASE=EP['TARGET']+'/gpu-c'
OLD=BASE+'/'+GPU
LIVE=TARGET+'/gpu-c/'+GPU
UNIT='NativeAdrenoPublish.o'
RECEIPTS=(STAMP,'gpu-c/gpu-build.json','gpu-c/upstream.json')
API=EP['API']|{'_native_adreno_surface_fences'}


def need(ok,why):
    if not ok:
        raise ValueError('TIMING430 '+str(why))


def validated(resolve,prev):
    receipt=resolve(TARGET+'/'+STAMP)
    need(sha(receipt)==PIN,'different receipt')
    r=read(receipt)
    need(set(r['required'])==API and r['changed']==[UNIT] and not r['device'] and
         r['parent'][OLD]==prev['products']['gpu-c/'+GPU] and
         r['parent'][EP['TARGET']+'/'+EP['REL'][CDC]]==prev['products'][EP['REL'][CDC]],
         'requires EPSS430 GPU and CDC')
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
         [n for n,h in r['gpu'].items() if prev['gpu'][n]!=h]==[UNIT] and
         m['object_hashes']=={TARGET+'/gpu-c/'+n:h for n,h in r['gpu'].items()} and
         m['recompiled']==u['compiled']==[UNIT] and len(u['unchanged_objects'])==38 and
         u['prior']==BASE and m['epss430'] and u['epss430'] and m['timing430'] and u['timing430'] and
         m['cp_irq_archive_sha256']==u['gpu_sha256']==r['products']['gpu-c/'+GPU] and
         u['gpu_build_sha256']==r['products']['gpu-c/gpu-build.json'] and
         m['kernel_abi_sha256']==base['kernel_abi_sha256']==r['products']['gpu-c/adreno740/NativeAdrenoABI.h'] and
         all(m[key]==base[key] for key in ('objects','cpu_pair','undefined','cp_irq_intid','orderly_edl')),
         'publisher, ABI, CPU or IRQ drift')
    return r


def check(resolve):
    return validated(resolve,EP['check'](resolve))


def pairing(meta,resolve):
    need(meta.get('epss430')==EP['TARGET'],'EPSS430 must be selected first')
    profile=meta['upstream_gop']
    closed=profile.get('dbv_drain') is True
    release=None
    if profile.get('adreno433'):
        need(closed and profile.get('common_layers') and profile.get('radio433') and
             profile.get('removable_smem') and profile.get('owned_civac') is False, 'mixed native providers')
        release=read(HERE.parent/'runtime433/release.json')
    display=str(STAGE/'runtime433/scan-c') if release else CLOSED_DISPLAY if closed else DISPLAY
    need(profile['display']==profile['hardware']==meta['display']==display and
         profile['apps']==str(STAGE/'runtime430/boot') and profile.get('dbv_latest') is True,
         'requires the selected display and R430 application group')
    prev,bound=EP['pairing'](meta,resolve)
    need(all(meta['receipts'].get(p)==h for p,h in bound.items()),'EPSS430 receipts')
    r=validated(resolve,prev)
    # The proof shortcut has one consumer. Require its live domain check,
    # mapping serial assignment, leaf guard and final post-fence recheck.
    name=display+'/official.json'
    info=resolve(name)
    need(meta['receipts'].get(name)==sha(info)==(release['scan'] if release else CLOSED_PIN if closed else SCAN_PIN),'unbound display')
    d=read(info)
    for k in ('dbv_drain','dbv_ceiling','handoff_ack'):
        need(bool(d.get(k))==closed and bool(profile.get(k))==closed,'mismatched display '+k)
    backend='0e78e3dece188f201af7b8cdf6fd7469df20bd8265479e4e8af1dd7530f82a0d' if closed else SCAN_BACKEND
    member='ef66d4c9015a434eb803b0eb3e27b76958b48e0928e95c3d024cb99ccf7273bb' if closed else SCAN_MEMBER
    if release:
        backend,member=release['backend'],release['backend_member']
    need(d.get('dbv_latest') is True and d['writer_generation'] and d['native_mdss'] and
         d['generated']['HoujiDpu10Backend.cpp']==backend and
         d['generated']['Nx769jDpuSmmu.cpp']=='4195ad9752d23ce0eda9ee9add20c4bea07072e16e17d1b7181504fb1fd6b78b' and
         d['members']['HoujiDpu10Backend.o']==member and
         d['members']['Nx769jDpuSmmu.o']=='2852aefd410cdf4599da54198106ae4b6f2064d57e3095f7ee844c80833f226f' and
         '_native_adreno_surface_fences' in d['imports'],'different scanout proof contract')
    bound.update({TARGET+'/'+n:sha(resolve(TARGET+'/'+n)) for n in RECEIPTS})
    return r,bound,prev


def archive_args(command,name):
    return [str(x) for x in command if PurePosixPath(str(x).split(',')[-1]).name==name]


def select(meta,folder,libs):
    need(str(folder)==TARGET and 'timing430' not in meta,'unexpected or repeated selection')
    r,bound,prev=pairing(meta,Path)
    result=list(libs)
    need(archive_args(result,GPU)==[FORCE+OLD] and
         archive_args(result,CDC)==[FORCE+EP['TARGET']+'/'+EP['REL'][CDC]] and
         not any(archive_args(result,n) for n in (UNIT,'NX769JGpu.combined.o','libNX769JGpu.parts.a')),
         'unexpected archive or extra publisher')
    result[result.index(FORCE+OLD)]=FORCE+LIVE
    meta['timing430']=TARGET
    meta['receipts'].update(bound)
    return result,API


def verified(meta,link,resolve,pins,parent):
    need(meta.get('timing430')==TARGET,'wrong stage')
    r,bound,prev=pairing(meta,resolve)
    need(all(meta['receipts'].get(n)==h for n,h in bound.items()) and
         API<=set(link['required']),'missing receipts or symbols')
    orig=EP['BASE'][GPU]+'/'+GPU
    need(parent==prev['parent'][orig]==sha(resolve(orig)),'wrong original A750')
    EP['audit_archive'](meta,link,resolve,pins,CDC,prev['parent'][EP['BASE'][CDC]+'/'+CDC])
    need([n for n in link['archives'] if PurePosixPath(n).name==GPU]==[LIVE] and
         link['archives'].get(LIVE)==pins[GPU]==r['products']['gpu-c/'+GPU] and
         archive_args(link['command'],GPU)==[FORCE+LIVE] and
         archive_args(link['command'],CDC)==[FORCE+EP['TARGET']+'/'+EP['REL'][CDC]] and
         not any(archive_args(link['command'],n) for n in (UNIT,'NX769JGpu.combined.o','libNX769JGpu.parts.a')),
         'GPU or CDC link mismatch')
    return set(bound)


def audit_gpu(meta,link,resolve,pins,parent):
    verified(meta,link,resolve,pins,parent)
    return True


def audit(meta,link,resolve,pins):
    orig=EP['BASE'][GPU]+'/'+GPU
    return verified(meta,link,resolve,pins,sha(resolve(orig)))
