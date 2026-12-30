#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build or verify R420 native Wi-Fi consumers. The boot authority stays external."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import runpy
import shlex
import shutil
import subprocess as sp
import tempfile

HERE=Path(__file__).resolve().parent
BOARD=HERE.parents[1]
BASE=runpy.run_path(str(BOARD/'package/wcn418/build.py'))
PAIR=runpy.run_path(str(BOARD/'package/radio417/radio.py'))
ROOT=BASE['ROOT']
NET=ROOT.parent/'wifi-live2'
APPS=ROOT/'wcn418'
ORIGINAL=ROOT/'radio417'
PARENT=ROOT/'link39'
need,sha,read,symbols=(BASE[n] for n in ('need','sha','read','symbols'))
APPS_PIN='41bb9990d465fe923d8cbb882a0a37d4c06aef050c8064e3ba87d1260ee744c8'
PAIR_PIN='189ebaaed1e3ea8a753c9c5ec670322d0a1943612b46b067b7f3810dd32e08b8'
LINK_PIN='0897b7779288345ecbdf513be1232341ff77a5290e9000c2520ac0b4e6094b7f'
WIFI=PAIR['WIFI']
WORKER='__ZN7nx_kiwi17workerObservationEPVK14NX_RAIL_REPORT'
HISTORY='__ZN12nx769j_power11first_stage13priorRequestsERKNS0_10WcnHistoryEyNS0_9AuthorityENS0_6DbViewEPVK14NX_RAIL_REPORTRA8_N8nx_radio7WcnVoteE'
API=BASE['API']|{WORKER,HISTORY,
    '__ZN7nx_kiwi11prepareWlanERKNS_5GrantERKN7nx_wifi8platform9ProvidersERNS_6ReportERKNS_12WlanEvidenceE',
    '__ZNK7nx_kiwi12WlanEvidence7currentERKNS_5GrantE',
    '__ZNK12nx769j_power11first_stage6DbView7resolveERA16_j'}
LD=['/opt/unixnu-linux/CommandLineTools/usr/bin/ld','-r','-arch','arm64e',
    '-platform_version','ios','27.0','27.0','-all_load']
UNIT='Wcn420.o'
STAMP='radio420.json'
LOCK=HERE/'radio420-lock.json'
SOURCES=('publish-once.patch','early-wlan.patch','entry.patch','build.py',
         'Drv2Capture.h','EarlyData.h','WcnEvidence.h','WcnEvidence.cpp','WcnHistory.cpp')


def validate(meta,folder,resolve):
    need(PurePosixPath(folder).is_absolute() and '..' not in PurePosixPath(folder).parts,
         'Expected an absolute radio420 workspace')
    need(meta.get('wcn418')==str(APPS) and meta.get('radio417')==str(ORIGINAL) and
         meta['receipts'].get(str(APPS/'wcn418.json'))==APPS_PIN and
         sha(resolve(str(APPS/'wcn418.json')))==APPS_PIN and
         meta['receipts'].get(str(ORIGINAL/'radio.json'))==PAIR_PIN and
         sha(resolve(str(ORIGINAL/'radio.json')))==PAIR_PIN,'Wrong application or radio ancestry')
    BASE['check_receipt'](str(APPS),resolve)
    bt,old,old_combined=PAIR['verify'](meta,str(ORIGINAL),resolve)
    trusted=read(LOCK)
    get=lambda name:resolve(folder+'/'+name)
    rec=read(get(STAMP))
    need(sha(get(STAMP))==trusted['receipt'] and rec['products']==trusted['products'] and
         rec['profile']=='ios-27.0.1-24A446' and rec['target']=='arm64e-apple-ios27.0' and
         rec['baseline']==LINK_PIN and rec['owner_parent']==APPS_PIN and rec['radio_parent']==PAIR_PIN and
         rec['grant'] is False and rec['efi_producer'] is False and rec['device'] is False and
         set(rec['exports'])==API and BASE['BIND']<=set(rec['imports']) and
         rec['retained']==132 and rec['changed']==['WifiWorker.o'] and rec['ath12k']==125,
         'R420 native consumer receipt mismatch')
    for name,expected in rec['sources'].items():
        p=BOARD/name
        need(p.resolve().is_relative_to(BOARD) and sha(p)==expected,'R420 source drift '+name)
    for name,expected in trusted['products'].items():
        need(sha(get(name))==expected,'R420 native artifact changed '+name)
    need(sha(resolve(old))==PAIR['WIFI_LIB'] and old_combined!=rec['products']['wireless.o'] and
         rec['products'][WIFI]!=PAIR['WIFI_LIB'] and
         rec['products'][UNIT]!=BASE['WORKER'],'Expected a paired Wi-Fi replacement')
    return rec['products'],bt,old


def select(meta,folder,apps,wifi):
    need('radio420' not in meta and 'wcn418' not in meta and apps.resolve()==APPS and
         folder.resolve()==ROOT/'radio420','Expected the pinned R420 pair and R418 boot hooks')
    # Validate R418 as the source of the existing app and shutdown hooks.
    # Its original owner object is never passed to the new link.
    BASE['select'](meta,apps)
    path=str(folder.resolve())
    products,_,old=validate(meta,path,Path)
    need(Path(old)==wifi and meta['wireless']==read(ORIGINAL/'radio.json')['wifi']['combined'],
         'R417 is not the radio input')
    meta['radio420']=path
    meta['wireless']=products['wireless.o']
    stamp=folder/STAMP
    meta['receipts'][str(stamp)]=sha(stamp)
    return folder/UNIT,folder/WIFI,API


def audit(meta,link,resolve,pins):
    path=meta['radio420']
    products,bt,_=validate(meta,path,resolve)
    cmd=link['command']
    stamp=path+'/'+STAMP
    need(path==str(ROOT/'radio420') and meta['receipts'].get(stamp)==sha(resolve(stamp)) and
         cmd[-5]==path+'/'+UNIT and cmd.count(cmd[-5])==1 and
         not any(Path(z).name in ('WcnOwner.o','WcnEvidence.o','WcnHistory.o','Drv2Capture.o',
                                  'EarlyWcn.o','EarlyWcn.obj') for z in cmd) and
         API|PAIR['COEX']|{PAIR['FREQ']}<=set(link['required']) and
         pins[PAIR['ARCHIVE']]==link['archives'][bt]==PAIR['BT_LIB'] and
         cmd.count('-Wl,-force_load,'+bt)==1 and
         meta['bluetooth']+'/'+PAIR['ARCHIVE'] not in link['archives'] and
         link['wifi']==products[WIFI] and
         meta['wireless']==products['wireless.o']==sha(resolve(cmd[-1])),
         'R420 radio owner, WCN executor or Bluetooth pair is stale')
    return stamp


def command(args,cwd):
    sp.run(args,cwd=cwd,check=True,timeout=120)


def members(archive,at):
    listed=sp.check_output(['llvm-ar','t',archive],text=True).splitlines()
    need(len(set(listed))==len(listed)==133 and all(Path(x).name==x and x.endswith('.o') for x in listed),
         'Unexpected wireless member layout')
    with tempfile.TemporaryDirectory(dir=at) as temp:
        command(['llvm-ar','x',archive],temp)
        return {n:sha(Path(temp)/n) for n in listed}


def build(out,check):
    need(out==ROOT/'radio420','Expected an isolated radio420 output')
    need(sha(PARENT/'native.json')==LINK_PIN and sha(APPS/'wcn418.json')==APPS_PIN and
         sha(ORIGINAL/'radio.json')==PAIR_PIN and sha(NET/'wifi-archive.json')==PAIR['NETWORK'] and
         sha(NET/'WifiWorker.cpp')=='366c7c46c4e24748d5491af3f75c786d3be31fa6eb1f1d9cd90725b4fcf41f89',
         'Review the real R418 inputs')
    link=read(PARENT/'native.json')
    meta=link['peripherals']
    BASE['audit'](meta,link,Path)
    bt,old,prior=PAIR['verify'](meta,meta['radio417'],Path)
    need(prior==sha(PARENT/'wireless.o') and sha(Path(old))==PAIR['WIFI_LIB'],
         'R417 radio pair changed')
    if check:
        validate(meta,str(out),Path)
        print('PASS R420 locked products and native inputs',sha(out/STAMP))
        return
    out.mkdir(parents=True,exist_ok=False)
    os.environ['TMPDIR']=str(out)
    for p in (BASE['HERE']/'WcnOwner.cpp',NET/'WifiWorker.cpp'):
        shutil.copyfile(p,out/p.name)
    for p in ('publish-once.patch','early-wlan.patch'):
        command(['patch','--batch','--forward','--fuzz=0','-p1','-i',HERE/p],out)
    need(not list(out.glob('*.rej')) and not list(out.glob('*.orig')),'Patch offsets or rejects')
    src={BASE['HERE']/'WcnOwner.cpp'}|{HERE/n for n in SOURCES}
    inputs=[out/'WcnOwner.cpp',out/'WifiWorker.cpp',HERE/'WcnHistory.cpp',HERE/'WcnEvidence.cpp']
    cwd=BASE['OBJ']/'iokit/DEVELOPMENT'
    commands={}
    for f in inputs:
        obj=out/(f.stem+'.o')
        dep=obj.with_suffix('.d')
        args=read(APPS/'wcn418.json')['command']
        need(args[3]=='-o' and args[-3:-1]==['-MD','-MF'] and '--target=arm64e-apple-ios27.0' in args,
             'Wrong R418 native target')
        args[2],args[4],args[-1]=str(f),str(obj),str(dep)
        args[5:5]=['-I',str(BASE['HERE']),'-fdebug-prefix-map='+str(out)+'=NX769J-R420',
                   '-fmacro-prefix-map='+str(out)+'=NX769J-R420']
        command(args,cwd)
        commands[obj.name]=args
        target,_,raw=dep.read_text().replace('\\\n',' ').partition(':')
        deps={(cwd/n).resolve() for n in shlex.split(raw)}
        need(shlex.split(target)==[str(obj)] and f in deps and
             not any(p.name in ('Drv2Capture.cpp','EarlyWcn.c','Replay.h') for p in deps),
             'Unexpected native dependency')
        src.update(p for p in deps if p.is_relative_to(BOARD))
    combined=out/UNIT
    command([*LD,'-o',combined,out/'WcnOwner.o',out/'WcnEvidence.o',out/'WcnHistory.o'],out)
    require=symbols(combined,'-ju')
    need(symbols(combined,'-jgU')==API and BASE['BIND']<=require and
         not require-symbols(PARENT/'adapters.native','-jgU') and
         WORKER in symbols(out/'WifiWorker.o','-ju'),'Unexpected native consumer ABI')
    archive=out/WIFI
    shutil.copyfile(old,archive)
    command(['llvm-ar','r',archive,out/'WifiWorker.o'],out)
    previous,current=members(old,out),members(archive,out)
    changed=[n for n,h in current.items() if previous[n]!=h]
    need(list(previous)==list(current) and changed==['WifiWorker.o'] and
         current['WifiWorker.o']==sha(out/'WifiWorker.o'),'Replaced a non-worker object')
    flags=[]
    for seg,names,dest in [('__TEXT',('__cstring','__const'),'__NXWIFI_RO'),
                           ('__DATA',('__data','__bss','__common'),'__NXWIFI_RW')]:
        for name in names:
            flags.extend(['-rename_section',seg,name,dest,name])
    command([*LD,*flags,'-o',out/'wireless.o',archive],out)
    cmd=link['command']
    test=out/'partial.o'
    command([*LD,'-o',test,bt,ROOT/'power-after417/libNX769JBattery.a',combined,
             cmd[-4],cmd[-3],out/'wireless.o'],out)
    names=Counter(sp.check_output(['llvm-nm','-jgU',test],text=True).splitlines())
    expected=API|BASE['BIND']|PAIR['COEX']|{PAIR['FREQ'],'_nx769j_wcn_preflight',
        '_nx769j_wcn_pdc_stop','_nx769j_prelink_wifi_stop','_nx769j_prelink_wifi_storage_ready',
        '_nx769j_bluetooth_start','_nx769j_prelink_bluetooth_stop'}
    need(all(names[k]==1 for k in expected) and not expected&symbols(test,'-ju') and
         test.read_bytes().count(b'NX9RAIL1')==1 and not any('NxWcnEarlyCapture' in n or
         'Capture@first_stage' in n for n in names),'Radio partial link failed')
    products={p.name:sha(p) for p in sorted(out.iterdir()) if p.suffix in ('.cpp','.o','.a')}
    report=dict(profile='ios-27.0.1-24A446',target='arm64e-apple-ios27.0',baseline=LINK_PIN,
                owner_parent=APPS_PIN,radio_parent=PAIR_PIN,grant=False,efi_producer=False,
                device=False,exports=sorted(API),imports=sorted(require),changed=changed,
                retained=132,ath12k=125,products=products,commands=commands,
                sources={p.relative_to(BOARD).as_posix():sha(p) for p in sorted(src)})
    (out/STAMP).write_text(json.dumps(report,indent=2)+'\n')
    print('PASS R420',len(expected),'unique ABI entries, preserved 132/133 Wi-Fi members',
          sha(out/STAMP),flush=True)
    validate(meta,str(out),Path)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=ROOT/'radio420')
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    build(args.out.resolve(),args.check)
