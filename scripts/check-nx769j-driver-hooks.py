#!/usr/bin/env python3
"""Compile the native and legacy startup/shutdown branches in an isolated overlay."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
ROOT=Path(__file__).resolve().parents[1]


def check(tree,out):
    tree=tree.resolve();out.mkdir(parents=True,exist_ok=False)
    files=['bsd/kern/bsd_init.c','bsd/kern/kern_shutdown.c']
    for path in files:
        dest=out/path;dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(tree/'.cache/xnu-work'/path,dest)
    patch=ROOT/'patches/xnu-12377/nx769j-native-driver-framework.patch'
    subprocess.run(['git','apply',str(patch)],cwd=out,check=True)
    report={'patch_sha256':hashlib.sha256(patch.read_bytes()).hexdigest(),'cases':[]}
    for source,hook,old in [('bsd_init','nx769j_native_driver_startup','native_source_storage_start'),
                            ('kern_shutdown','nx769j_native_driver_quiesce',None)]:
        recipe=tree/f'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT/{source}.o.json'
        record=json.loads(recipe.read_text().strip().rstrip(','))
        for enabled in (0,1):
            dest=out/f'{source}-{enabled}.o';command=[];args=iter(record['arguments'])
            for arg in args:
                if arg in ('-MJ','-MF','-MT','-MQ','--serialize-diagnostics'):next(args)
                elif arg in ('-MD','-MMD','-MP'):pass
                elif arg=='-o':next(args);command+=['-o',str(dest)]
                else:command.append(str(out/'bsd/kern'/f'{source}.c') if arg==record['file'] else arg)
            command.append(f'-DXNU_NX769J_DRIVER_FRAMEWORK={enabled}')
            result=subprocess.run(command,cwd=record['directory'],capture_output=True,text=True)
            (out/f'{source}-{enabled}.log').write_text(result.stdout+result.stderr)
            if result.returncode:raise RuntimeError(result.stderr[-2500:])
            symbols=subprocess.check_output(['llvm-nm','--undefined-only',str(dest)],text=True)
            if ('_'+hook in symbols)!=bool(enabled):raise ValueError('native hook selection mismatch')
            if old and ('_'+old in symbols)!=(not enabled):raise ValueError('legacy storage hook mismatch')
            if source=='bsd_init' and enabled:
                legacy=['native_source_storage_start','native_mobile_graphics_client_probe',
                    'native_legacy_display_probe','native_legacy_display_late_probe',
                    'nx769j_gpu_start','native_verified_root_probe','native_adreno_firmware_probe',
                    'native_adreno_pm4_probe','native_smmu4k_probe','native_constants_probe']
                exports=subprocess.check_output(['llvm-nm','--defined-only',str(dest)],text=True)
                if any('_'+name in symbols for name in legacy):raise ValueError('legacy driver bypass remains')
                if any('_'+name in exports for name in ('native_apfs_probe_checkpoint',
                    'native_iogpu_probe_checkpoint','native_mobile_graphics_probe_checkpoint')):
                    raise ValueError('legacy fileset loader remains in resident branch')
            (out/f'{source}-{enabled}.symbols').write_text(symbols)
            report['cases'].append({'source':source,'enabled':enabled,'command':command,
                'object_sha256':hashlib.sha256(dest.read_bytes()).hexdigest()})
            print('PASS hook',source,'native='+str(enabled),flush=True)
    (out/'result.json').write_text(json.dumps(report,indent=2)+'\n')
    return report


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--tree',type=Path,required=True)
    cli.add_argument('--out',type=Path,required=True)
    args=cli.parse_args();check(args.tree,args.out)
