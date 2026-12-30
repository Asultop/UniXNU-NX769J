# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Select the paired CDC and GPU derivatives after the R430 parent checks."""
from pathlib import Path, PurePosixPath
import hashlib
import json

HERE=Path(__file__).resolve().parent
STAGE=PurePosixPath('/home/alivn/unixnu-out/prelink-revival')
TARGET=str(STAGE/'epss430')
GPU='libNX769JGpu.a'
CDC='libNX769JCdc.a'
FORCE='-Wl,-force_load,'
STAMP='epss430.json'
PIN='1c3a4eedcdd86e4833021d4439b46f280a8707274819d4fa7718cd9ea8f72f5b'
BASE={GPU:str(STAGE/'perf426/gpu-c'),CDC:str(STAGE/'radio_native424')}
REL={GPU:'gpu-c/'+GPU,CDC:'cdc/'+CDC}
RECEIPTS=(STAMP,'gpu-c/gpu-build.json','gpu-c/upstream.json')
API={'_nx769j_smp_wake','_nx769j_last_touch_abs','_nx769j_opp_touch',
     '_nx769j_opp_tick','_nx769j_compositor_submits'}

def need(ok,why):
    if not ok:
        raise ValueError('EPSS430 '+str(why))

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def read(p):
    return json.loads(p.read_bytes())

def check(resolve):
    receipt=resolve(TARGET+'/'+STAMP)
    need(sha(receipt)==PIN,'unexpected receipt')
    r=read(receipt)
    need(set(r['required'])==API and r['changed']==['Nx769jPanel.o','NativeAdrenoPublish.o'] and
         r['cap_khz']==1400000 and not r['ddr_vote'] and not r['l3_vote'],'policy')
    for name,h in r['sources'].items():
        need(sha(HERE/name)==h,name)
    for name,h in r['parent'].items():
        need(sha(resolve(name))==h,'parent '+name)
    for name,h in r['products'].items():
        need(sha(resolve(TARGET+'/'+name))==h,'product '+name)
    c=read(resolve(BASE[CDC]+'/radio424.json'))
    g=read(resolve(BASE[GPU]+'/gpu-build.json'))
    m=read(resolve(TARGET+'/gpu-c/gpu-build.json'))
    u=read(resolve(TARGET+'/gpu-c/upstream.json'))
    for name,old,delta,count,key in (
            (CDC,c['members'][CDC],'Nx769jPanel.o',6,'cdc'),
            (GPU,{PurePosixPath(p).name:h for p,h in g['object_hashes'].items()},'NativeAdrenoPublish.o',39,'gpu')):
        new=r[key]
        need(len(old)==count and old.keys()==new.keys() and
             [n for n in old if old[n]!=new[n]]==[delta],name+' extra replacement')
    need(m['epss430'] and m['recompiled']==['NativeAdrenoPublish.o'] and
         m['object_hashes']=={TARGET+'/gpu-c/'+n:h for n,h in r['gpu'].items()} and
         m['cp_irq_archive_sha256']==u['gpu_sha256']==r['products'][REL[GPU]] and
         u['gpu_build_sha256']==r['products']['gpu-c/gpu-build.json'] and
         set(m['undefined'])==set(g['undefined'])|{'_nx769j_smp_wake'} and
         u['prior']==BASE[GPU] and m['kernel_abi_sha256']==g['kernel_abi_sha256']==
         r['products']['gpu-c/adreno740/NativeAdrenoABI.h'],'GPU ABI or wake contract')
    return r

def pairing(meta,resolve):
    m=meta['upstream_gop']
    closed=m.get('dbv_drain') is True
    need(not closed or (m.get('dbv_latest') is True and m.get('dbv_ceiling') is True and
                        m.get('handoff_ack') is True),'missing R432 group')
    group='runtime433' if closed and m.get('adreno433') else 'runtime432' if closed else 'runtime431' if m.get('dbv_latest') is True else 'runtime430'
    need(m['gpu']==BASE[GPU] and m['display']==str(STAGE/group/'scan-c') and
         m['apps']==str(STAGE/'runtime430/boot') and meta['radio424']==BASE[CDC] and
         m.get('writer_generation') and m.get('producer_preflight') and
         {'radio420','radio425','radio428'}<=meta.keys(),'requires the R430 parent group')
    r=check(resolve)
    bound={TARGET+'/'+n:sha(resolve(TARGET+'/'+n)) for n in RECEIPTS}
    return r,bound

def select(meta,folder,libs):
    need(str(folder)==TARGET and 'epss430' not in meta,'unexpected or repeated selection')
    r,bound=pairing(meta,Path)
    result=list(libs)
    for name in REL:
        old=BASE[name]+'/'+name
        slots=[i for i,x in enumerate(result) if str(x).startswith(FORCE) and
               PurePosixPath(str(x)[len(FORCE):]).name==name]
        need(len(slots)==1 and result[slots[0]]==FORCE+old and
             r['parent'][old]==sha(Path(old)),'unverified parent '+name)
        result[slots[0]]=FORCE+TARGET+'/'+REL[name]
    meta['epss430']=TARGET
    meta['receipts'].update(bound)
    return result,API

def audit_archive(meta,link,resolve,pins,name,original):
    need(meta['epss430']==TARGET,'wrong stage')
    receipt=resolve(TARGET+'/'+STAMP)
    need(sha(receipt)==PIN and meta['receipts'].get(TARGET+'/'+STAMP)==PIN,'pair changed')
    r=read(receipt)
    old=BASE[name]+'/'+name
    path=TARGET+'/'+REL[name]
    need(original==r['parent'][old]==sha(resolve(old)) and
         link['archives'].get(path)==pins[name]==r['products'][REL[name]]==sha(resolve(path)) and
         old not in link['archives'] and
         [x for x in link['command'] if x.startswith(FORCE) and PurePosixPath(x[len(FORCE):]).name==name]
         ==[FORCE+path] and
         not any(PurePosixPath(x).name in (name,*r['changed']) and not x.startswith(FORCE)
                 for x in link['command']),name+' link mismatch')
    return True

def audit_cdc(meta,link,resolve,pins,parent):
    return audit_archive(meta,link,resolve,pins,CDC,parent['products'][CDC])

def audit_gpu(meta,link,resolve,pins,parent):
    return audit_archive(meta,link,resolve,pins,GPU,parent)

def audit(meta,link,resolve,pins):
    r,bound=pairing(meta,resolve)
    need(all(meta['receipts'].get(n)==h for n,h in bound.items()) and
         API<=set(link['required']),'missing receipts or symbols')
    for name in REL:
        audit_archive(meta,link,resolve,pins,name,r['parent'][BASE[name]+'/'+name])
    return set(bound)
