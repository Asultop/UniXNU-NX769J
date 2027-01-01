#!/usr/bin/env python3
"""Compile the NX769J DPU/GOP providers and lifecycle adapter against exact XNU records."""
from nx769j_soc import soc_root
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[1]

def check(tree,out):
    tree=tree.resolve();out.mkdir(parents=True,exist_ok=False);sys.path.insert(0,str(tree/'scripts'))
    recipe=tree/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
    record=json.loads(recipe.read_text().strip().rstrip(','))
    compiler=runpy.run_path(str(ROOT/'scripts/build-nx769j-battery.py'))['compile_command']
    units=[('LegacyDisplayProbe.cpp',ROOT/'package/display/LegacyDisplayProbe.cpp'),
           ('Nx769jDpuSmmu.cpp',ROOT/'package/display/Nx769jDpuSmmu.cpp'),
           ('DpuQualifyProbe.cpp',ROOT/'package/display/dpu/DpuQualifyProbe.cpp'),
           ('Nx769jDisplayAdapter.cpp',ROOT/'package/drivers/Nx769jDisplayAdapter.cpp')]
    objects=[];commands=[]
    for name,source in units:
        obj=out/(name+'.o')
        command=compiler(record,obj,source,tree)+['-I',str(ROOT/'package/drivers'),'-I',str(ROOT/'package/display'),
            '-I',str(ROOT/'package/display/dpu'),'-I',str(ROOT/'package/usb'),
            '-I',str(soc_root(ROOT) / 'kits/Sm8650Platform'),'-mgeneral-regs-only','-mstrict-align',
            '-Wno-missing-field-initializers','-DNX769J_HID_27=1','-DXNU_NATIVE_LEGACY_DISPLAY=1']
        subprocess.run(command,cwd=record['directory'],check=True)
        objects.append(obj);commands.append(command)
    archive=out/'libNX769JDisplay.a';subprocess.run(['llvm-ar','rcs',str(archive),*(str(x) for x in objects)],check=True)
    symbols=subprocess.check_output(['llvm-nm','--defined-only','--extern-only',str(archive)],text=True)
    defined={line.split()[-1] for line in symbols.splitlines() if len(line.split())>=3}
    for name in ('nx769j_driver_ops_display','nx769j_display_dpu_start','nx769j_display_dpu_retire','nx769j_dpu_qualify_probe','nx769j_dpu_pipe_mask'):
        if '_'+name not in defined:raise ValueError('missing display export '+name)
    result={'device':'NX769J','os':'ios-27.0.1-24A446','hardware_qualified':False,'recipe':str(recipe),
        'recipe_sha256':hashlib.sha256(recipe.read_bytes()).hexdigest(),'archive':str(archive),
        'archive_sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'commands':commands,'symbols':symbols,
        'source_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for _,p in units}}
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n');print('display provider:',result['archive_sha256']);return result

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('--tree',type=Path,required=True);cli.add_argument('--out',type=Path,required=True)
    args=cli.parse_args();check(args.tree,args.out)
