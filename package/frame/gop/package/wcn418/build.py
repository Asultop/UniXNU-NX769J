#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build an independent WCN owner and verify the two native39 consumers."""
from pathlib import Path
from hashlib import sha256
import argparse
import json
import os
import shlex
import shutil
import subprocess as sp

HERE=Path(__file__).resolve().parent
BOARD=HERE.parents[1]
ROOT=Path.home()/'unixnu-out/prelink-revival'
APPS=Path('/mnt/d/Unixnu-build/out/prelink-revival/apps/native39')
TREE=ROOT.parent/'r87-stream-round1/nx769j/ios-27.0.1-24A446/nx769j_ios27_ram/tree'
OBJ=TREE/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
EXEC='961f20f8f6503406137cafd0368be2b93e67d64f53ee81175fc57b30e8c8da11'
AIR='b1b575962834cbe9fef037389009a23209a4f164a6eab1d4e29d263f8f08692c'
ARMED='1e5b5c729a81f9b53235c4f54ee8797e3eb2e6ccabaca098f3bbc4b6910cc93b'
STOP='0c1f21cfdef2628634aebd93d648965c4fc10448584fc024e271c4e931b263e5'
KIWI='c0a2c3be543ea041b1079accda905e9239eba01653f81c87786c85fc34d3fcfb'
ABI='7469ac71f783fd0f5217eaadec1f18ade53de87adb6d023f27239832986c2c3a'
WORKER='98f8cee0e1f64d10fa6e6186cad73b5ae2b4b5af0340d21be9e73aee36aa4682'
API={'__ZN7nx_kiwi11prepareWlanERKNS_5GrantERKN7nx_wifi8platform9ProvidersERNS_6ReportE',
     '__ZN7nx_kiwi16prepareBluetoothERKNS_5GrantERKN8nx_radio14BluetoothOwnerERKNS3_6WcnRscERNS_6ReportE',
     '_nx769j_wcn_owner_stop','_nx769j_wcn_publish'}
BIND={'_nx769j_wcn_pdc_prepare','_nx769j_prelink_bluetooth_bind',
      '__ZN7nx_wifi8provider9bindOwnerEyRKNS_8platform9ProvidersE','__ZN12nx769j_power8appsDrv2E'}


def need(ok,reason):
    if not ok:
        raise ValueError(reason)


def sha(p):
    need(p.is_file() and not p.is_symlink(),'Expected a regular input '+str(p))
    return sha256(p.read_bytes()).hexdigest()


def read(p):
    return json.loads(p.read_bytes())


def symbols(p,flag):
    return set(sp.check_output(['llvm-nm',flag,p],text=True).splitlines())


ORIGINAL='3f7fa5d13f6b45b9ef9e85eb4d92a943c215d94ca3ba896ab54ecf0f2fe6e9a1'


def app_inputs(root,meta):
    pins=dict(meta['outputs'])
    pins.update({'bsd/kern/'+k:v for k,v in meta['headers'].items()})
    actual={p.relative_to(root).as_posix():sha(p) for p in root.rglob('*')
            if p.is_file() and p!=root/'source.json'}
    need(not root.is_symlink() and not any(p.is_symlink() for p in root.rglob('*')) and
         len(pins)==15 and actual==pins, 'Incomplete or stale native39 inputs')
    return pins


def stage_apps(out,check):
    root=out/'boot'
    need(sha(APPS/'source.json')==ORIGINAL,'Native39 receipt drift')
    meta=read(APPS/'source.json')
    pins=app_inputs(APPS,meta)
    need(meta['headers']['Nx769jPrelinkAirWarm.inc']==AIR and
         meta['outputs']['bsd/kern/kern_exec.c']==EXEC,'Native39 inputs')
    patch=HERE/'publish.patch'
    meta['wcn418']=dict(parent=ORIGINAL,patch=sha(patch),owner=WORKER,grant=False)
    meta['headers']['Nx769jPrelinkAirWarm.inc']=ARMED
    if not check:
        root.mkdir()
        for name in pins:
            target=root/name
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(APPS/name,target)
        sp.run(['patch','--batch','--forward','--fuzz=0','-p1','-i',patch],
               cwd=root/'bsd/kern',check=True)
        (root/'source.json').write_text(json.dumps(meta,indent=2)+'\n')
    need(read(root/'source.json')==meta and
         [k for k,v in app_inputs(root,meta).items() if pins[k]!=v]==['bsd/kern/Nx769jPrelinkAirWarm.inc'],
         'Unexpected WCN activation source')
    digest=sha(root/'source.json')
    print('native39 source.json',digest,flush=True)
    return digest


def stop(path):
    sp.run(['patch','--batch','--forward','--fuzz=0','-p1','-i',HERE/'stop.patch'],
           cwd=path.parent,check=True)
    need('nx769j_wcn_owner_stop();' in path.read_text(),'Missing WCN stop')


def check_receipt(directory,resolve=Path):
    get=lambda n:resolve(str(directory)+'/'+n)
    rec=read(get('wcn418.json'))
    need(rec['owner']==sha(get('WcnOwner.o'))==WORKER and rec['kiwi']==KIWI and
         set(rec['exports'])==API and BIND<=set(rec['imports']) and not rec['grant'] and
         rec['target']=='arm64e-apple-ios27.0' and rec['profile']=='ios-27.0.1-24A446' and
         rec['air']==sha(get('boot/bsd/kern/Nx769jPrelinkAirWarm.inc'))==ARMED and
         rec['exec']==sha(get('boot/bsd/kern/kern_exec.c'))==EXEC and
         rec['apps']==sha(get('boot/source.json'))=='842307f7fbb208451f1a38a139b48ebb129c1fe1cae664218e57bda3dd4f5304' and rec['profile_inc']==ABI and
         all((BOARD/k).resolve().is_relative_to(BOARD) and sha(BOARD/k)==v
             for k,v in rec['sources'].items()),
         'Stale WCN418 source or member')


def select(meta,directory):
    need('kiwi' in meta and 'radio417' in meta and
         sha(Path(meta['kiwi'])/'kiwi.json')==KIWI, 'Need the paired WCN and R417 radio')
    directory=directory.resolve()
    check_receipt(directory)
    stamp=directory/'wcn418.json'
    meta['wcn418']=str(directory)
    meta['receipts'][str(stamp)]=sha(stamp)
    return directory/'WcnOwner.o'


def audit(meta,link,resolve):
    path=meta['wcn418']
    check_receipt(path,resolve)
    cmd=link['command']
    need('kiwi' in meta and 'radio417' in meta and cmd[-5]==path+'/WcnOwner.o' and
         cmd.count(cmd[-5])==1 and API<=set(link['required']),
         'WCN418 owner missing or duplicated')
    return path+'/wcn418.json'


def build(out,check):
    p=ROOT/'wcn-kiwi/kiwi.json'
    recipe=ROOT/'link38/overrides.json'
    need(sha(p)==KIWI and sha(recipe)=='02c14d9292de485f8216ea1609b1d924ba1fee3f8474f0c4bab625b706268595',
         'Review the selected R417 recipes')
    k=read(p)
    need(sha(p.parent/'Nx769jWcnKiwi.o')==k['object_sha256'] and not k['grant'] and
         all(sha(BOARD/key)==h for key,h in k['sources'].items()),'Mismatched PDC')
    wifi=ROOT.parent/'wifi-live2/Nx769jWifiProfile.inc'
    need(sha(wifi)==ABI,'Expected the NX WCN7850 layout')
    boot=out/'boot/bsd/kern'
    raw=read(recipe)
    shutdown=Path(raw['kern_shutdown.o']['source'])
    if not check:
        out.mkdir(parents=True,exist_ok=False)
        need(sha(shutdown)==raw['kern_shutdown.o']['source_sha256'],'Unexpected stop input')
        shutil.copyfile(shutdown,out/shutdown.name)
        stop(out/shutdown.name)
    appsha=stage_apps(out,check)
    need(sha(out/shutdown.name)==STOP,'Wrong shutdown stage')
    env=dict(os.environ,TMPDIR=str(out))
    owner=out/'WcnOwner.o'
    dep=out/'WcnOwner.d'
    cmd=[s.replace('/mnt/c/AsulTop/UniXNU-NX769J-Prelink',str(BOARD)) for s in k['command']]
    cwd=OBJ/'iokit/DEVELOPMENT'
    need(cmd[3]=='-o' and cmd[-2]=='-MF' and '--target=arm64e-apple-ios27.0' in cmd,'Bad recipe')
    cmd[2],cmd[4],cmd[-1]=str(HERE/'WcnOwner.cpp'),str(owner),str(dep)
    if not check:
        sp.run(cmd,cwd=cwd,env=env,check=True)
    imports=symbols(owner,'-ju')
    exports=symbols(owner,'-jgU')
    available=symbols(ROOT/'link38/adapters.native','-jgU')
    need(exports==API and not API&available and BIND<=imports and not imports-available,
         'Wrong owner ABI '+repr(imports-available))
    target,sep,inputs_raw=dep.read_text().replace('\\\n',' ').partition(':')
    deps={(cwd/n).resolve() for n in shlex.split(inputs_raw)}
    need(sep and shlex.split(target)==[str(owner)] and
         {HERE/'WcnOwner.cpp',HERE/'WcnOwner.h',wifi,BOARD/'drivers/Ath12kWifi/include/nw_abi.h'}<=deps,
         'Missing native WCN dependency')
    sources={f.relative_to(BOARD).as_posix():sha(f) for f in deps if f.is_relative_to(BOARD)}
    for f in (HERE/'build.py',HERE/'publish.patch',HERE/'stop.patch'):
        sources[f.relative_to(BOARD).as_posix()]=sha(f)
    consumers={}
    for name,slot,entry in (('kern_exec.o',634,'_nx769j_wcn_publish'),
                            ('kern_shutdown.o',647,'_nx769j_wcn_owner_stop')):
        original=raw[name]
        old=Path(original['source'])
        args=[v.replace(str(APPS.parent/'sdr37'),str(out/'boot')) for v in original['command']]
        need(original['slot']==slot and args[3]=='-o' and args[4]==str(ROOT/'link38'/name),
             'Unexpected consumer command')
        args[2],args[4]=str((boot if slot==634 else out)/old.name),str(out/name)
        args.insert(5,'-I'+str(boot))
        if not check:
            with (out/(name+'.log')).open('wb') as log:
                sp.run(args,cwd=OBJ/'bsd/DEVELOPMENT',env=env,check=True,stdout=log,stderr=log)
        baseline=ROOT/'link38'/name
        if slot==634:
            # Recompile unchanged native39 with the same XNU recipe to
            # distinguish its reuse-only changes from the WCN call.
            baseline=out/'native39-exec.o'
            control=[x.replace(str(out/'boot'),str(APPS)) for x in args]
            control[4]=str(baseline)
            if not check:
                with (out/'native39-exec.log').open('wb') as log:
                    sp.run(control,cwd=OBJ/'bsd/DEVELOPMENT',env=env,check=True,stdout=log,stderr=log)
        need(symbols(out/name,'-ju')==symbols(baseline,'-ju')|{entry} and
             symbols(out/name,'-jgU')==symbols(baseline,'-jgU'),
             'Unexpected changes to native consumer imports '+name)
        consumers[name]=dict(slot=slot,command=args,sha256=sha(out/name))
    report=dict(profile=k['profile'],target=k['target'],kiwi=KIWI,grant=False,hardware=False,
                owner=sha(owner),command=cmd,exports=sorted(exports),imports=sorted(imports),
                sources=dict(sorted(sources.items())),apps=appsha,exec=EXEC,air=ARMED,shutdown=STOP,
                profile_inc=ABI,consumers=consumers)
    stamp=out/'wcn418.json'
    print('WCN418',sha(owner),len(exports),'exports',len(imports),'imports',flush=True)
    if check:
        need(read(stamp)==report,'WCN owner receipt drift')
    else:
        stamp.write_text(json.dumps(report,indent=2)+'\n')
    check_receipt(out)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--out',type=Path,required=True)
    cli.add_argument('--check',action='store_true')
    args=cli.parse_args()
    build(args.out.resolve(),args.check)
