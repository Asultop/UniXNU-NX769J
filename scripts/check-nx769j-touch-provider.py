#!/usr/bin/env python3
"""Compile the GT9916R backend and lifecycle adapter with the exact XNU C++ record."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[1]

def check(tree,out):
    tree=tree.resolve();out.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(tree/'scripts'))
    recipe=tree/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
    record=json.loads(recipe.read_text().strip().rstrip(','))
    compiler=runpy.run_path(str(ROOT/'scripts/build-nx769j-battery.py'))['compile_command']
    units=[('GoodixBus.cpp',ROOT/'package/touch/GoodixBus.cpp',True),
           ('GoodixTouch.cpp',ROOT/'package/touch/GoodixTouch.cpp',True),
           ('Nx769jTouchAdapter.cpp',ROOT/'package/drivers/Nx769jTouchAdapter.cpp',False)]
    objects=[];commands=[]
    for name,source,goodix in units:
        obj=out/(name+'.o')
        command=compiler(record,obj,source,tree)+['-I',str(ROOT/'package/drivers'),'-I',str(ROOT/'package/touch'),
            '-mgeneral-regs-only','-mstrict-align','-Wno-missing-field-initializers']
        if goodix: command.append('-DNX769J_HID_27=1')
        subprocess.run(command,cwd=record['directory'],check=True)
        commands.append(command);objects.append(obj)
    archive=out/'libNX769JTouch.a'
    subprocess.run(['llvm-ar','rcs',str(archive),*(str(x) for x in objects)],check=True)
    symbols=subprocess.check_output(['llvm-nm','--defined-only','--extern-only',str(archive)],text=True)
    required=['nx769j_driver_ops_touch','nx769j_touch_start','nx769j_touch_ready','nx769j_touch_stop','nx769j_touch_polls']
    defined={line.split()[-1] for line in symbols.splitlines() if len(line.split())>=3}
    for name in required:
        if '_'+name not in defined: raise ValueError('missing touch export '+name)
    result={'device':'NX769J','os':'ios-27.0.1-24A446','hardware_qualified':False,
        'recipe':str(recipe),'recipe_sha256':hashlib.sha256(recipe.read_bytes()).hexdigest(),
        'archive':str(archive),'archive_sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),
        'commands':commands,'symbols':symbols,'source_sha256':{
            p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in
            ['package/touch/GoodixBus.cpp','package/touch/GoodixTouch.cpp','package/touch/GoodixBus.h',
             'package/touch/GoodixContacts.h','package/touch/GoodixDigitizer.h','package/drivers/Nx769jTouchAdapter.cpp']}}
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(f'GT9916R touch provider: {archive} sha256={result["archive_sha256"]}')
    return result

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('--tree',type=Path,required=True);cli.add_argument('--out',type=Path,required=True)
    args=cli.parse_args();check(args.tree,args.out)
