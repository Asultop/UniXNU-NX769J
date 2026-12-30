#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""NX769J isolated 24A446 A750 sources based on TB710FU ipados-27."""
import argparse, ast, hashlib, io, json, os, shutil, subprocess, tarfile
from pathlib import Path

TB='bf1f2570c52d35c55e71b088f0ab0604bdd43ba5'
PIN={'adreno740':('drivers/Adreno740','0bd6c5e4528833401bd635224862c3f111587866'),
     'smmu':('kits/ArmSmmu4K','83969cd874503e65997ff7639f7dcf3d0a92cd17'),
     'pm4':('kits/AdrenoPM4','282606b528b2595bc4274ea7490b62b323f35a5f'),
     'fw':('kits/AdrenoFirmware','20ad3d7aca14bd46aecab6335c780f5413fa054b')}
BUILDER='b6f6b5740148481a171c1f92d502e2b75c519c757d35d2a388c2098b6c743de7'
digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def git(repo,*args):return subprocess.check_output(['git','-C',repo,*args])
def prepare(args):
    out=args.out
    if any(out.is_relative_to(p) for p in [args.tb,args.device,args.tree]):
        raise ValueError('Expected a fresh output outside all source and build trees')
    builder=args.tb/'scripts/build-tb710fu-a750.py'
    if git(args.tb,'rev-parse','HEAD').decode().strip()!=TB or digest(builder)!=BUILDER:
        raise ValueError('Unexpected TB710FU revision or script')
    out.mkdir(parents=True,exist_ok=False)
    catalog=(args.tree/'components.toml').resolve().parent
    for key,(location,rev) in PIN.items():
        repo=catalog/location
        if git(repo,'rev-parse',rev).decode().strip()!=rev:raise ValueError(key)
        data=git(repo,'archive','--format=tar',rev)
        with tarfile.open(fileobj=io.BytesIO(data)) as f:f.extractall(out/key,filter='data')
    pkg=out/'package/Tb710fuA750';pkg.mkdir(parents=True)
    for f in (args.tb/'package/Tb710fuA750').glob('*'):
        if f.name=='Tb710fuA750ZapSource.h' or f.suffix not in ('.cpp','.h','.c'):continue
        (pkg/f.name).write_bytes(git(args.tb,'show',TB+':package/Tb710fuA750/'+f.name))
    (pkg.parent/'Tb710fuPowerPolicy.h').write_bytes(git(args.tb,'show',TB+':package/Tb710fuPowerPolicy.h'))
    views=out/'views';views.mkdir()
    wanted=('gen_hfi','gen_gpu_ctx','gen_publish','gen_submit')
    assigns=set(wanted)|{'c_sources','cpp_sources'}
    scope=dict(out=views,adreno=out/'adreno740',smmu=out/'smmu',fw_kit=out/'fw',pm4=out/'pm4',pkg=pkg,Path=Path)
    body=[]
    for node in ast.walk(ast.parse(builder.read_text())):
        if isinstance(node,ast.FunctionDef) and node.name in ('make_compile_view','build_compile_cmd'):
            body.append(node)
        if isinstance(node,ast.Assign) and len(node.targets)==1 and getattr(node.targets[0],'id',None) in assigns:
            body.append(node)
    assert len(body)==8
    exec(compile(ast.Module(body=sorted(body,key=lambda n:n.lineno),type_ignores=[]),str(builder),'exec'),scope)
    rec={'tb':TB,'builder':BUILDER,'pins':PIN,'views':{},'units':[]}
    for name in wanted:
        view=scope[name]
        dst=out/('fw' if name=='gen_hfi' else 'adreno740')/view.name
        rec['views'][view.name]={'before':digest(dst),'after':digest(view)}
        shutil.copyfile(view,dst)
    for unit in scope['c_sources']+scope['cpp_sources']:
        if unit.parent==views:unit=out/('fw' if unit==scope['gen_hfi'] else 'adreno740')/unit.name
        rec['units'].append(str(unit.relative_to(out)))
        assert unit.is_file(),str(unit)
    if len(scope['c_sources'])!=16 or len(scope['cpp_sources'])!=17:raise ValueError('Source count mismatch')
    (out/'prepared.json').write_text(json.dumps(rec,indent=2)+'\n')
    print('Prepared TB710FU 16 C, 17 C++, 4 checked views',out,flush=True)
    return scope,rec
def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ['tree','device','tb','out','overlay']:p.add_argument('--'+name,type=Path,required=name!='overlay')
    p.add_argument('--prepare-only',action='store_true')
    p.add_argument('--kernel',type=Path)
    p.add_argument('--cpu',type=Path)
    p.add_argument('--hooks',type=Path)
    p.add_argument('--nx-smmu',action='store_true')
    p.add_argument('--jobs',type=int,default=6)
    a=p.parse_args()
    for k in ['tree','device','tb','out','overlay','kernel','hooks','cpu']:
        if getattr(a,k):setattr(a,k,getattr(a,k).resolve())
    scope,rec=prepare(a)
    if not a.prepare_only:build(a,scope,rec)

from compile_tb import build
if __name__=='__main__':main()

