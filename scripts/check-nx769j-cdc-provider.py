#!/usr/bin/env python3
"""Build the real legacy/native CDC providers and audit the native import boundary."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[1]


def check(tree,out):
    tree=tree.resolve();out.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(tree/'scripts'))
    recipe=tree/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json'
    record=json.loads(recipe.read_text().strip().rstrip(','))
    builder=runpy.run_path(str(ROOT/'scripts/build-nx769j-cdc.py'))['build']
    cases=[];original=os.environ.copy();strict=None
    try:
        for enabled in (0,1):
            os.environ.update(UNIXNU_IPSW_BUILD='24A446',XNU_NATIVE_LEGACY_DISPLAY='0',XNU_RESIDENT_DRIVERS=str(enabled))
            archive=builder(record,ROOT/'package/usb',out/('native' if enabled else 'legacy'))
            defined=subprocess.check_output(['llvm-nm','--defined-only','--extern-only',str(archive)],text=True)
            undefined=subprocess.check_output(['llvm-nm','--undefined-only',str(archive)],text=True)
            exports={line.split()[-1] for line in defined.splitlines() if len(line.split())>=3}
            if enabled:
                for symbol in ('nx769j_cdc_start','nx769j_cdc_console','nx769j_cdc_panic_wait',
                    'nx769j_cdc_mailbox','nx769j_early_stage','nx769j_early_vectors_begin',
                    'nx769j_cdc_observer_probe','nx769j_cdc_observer_status','nx769j_cdc_observer_wait',
                    'nx769j_cdc_heartbeat_start','nx769j_cdc_heartbeat_stop','nx769j_cdc_kernel_heartbeat'):
                    if '_'+symbol not in exports:raise ValueError('missing native CDC export '+symbol)
                for prefix in ('_dwc3_','_nx769j_shot_','_Nx769jBattery','_nx769j_spmi_',
                    '_nx769j_panel_'):
                    if prefix in undefined:raise ValueError('native CDC imports a second hardware/late driver owner: '+prefix)
            cases.append({'native_observer':bool(enabled),'archive':str(archive),
                'archive_sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),
                'defined':defined,'undefined':undefined})
            print('PASS CDC provider native='+str(enabled),flush=True)
        compiler=runpy.run_path(str(ROOT/'scripts/build-nx769j-battery.py'))['compile_command']
        obj=out/'native-werror.o'
        command=compiler(record,obj,ROOT/'package/usb/Nx769jCdc.c',tree)+[
            '-DNX769J_CDC_EARLY=1','-DNX769J_CDC_BUILD="24A446"','-DNX769J_OBSERVER_USB_STATUS=1']
        subprocess.run(command,cwd=record['directory'],check=True)
        strict={'object':str(obj),'sha256':hashlib.sha256(obj.read_bytes()).hexdigest(),'command':command}
        print('PASS native CDC -Werror compile',flush=True)
    finally:
        os.environ.clear();os.environ.update(original)
    sources=['scripts/build-nx769j-cdc.py','scripts/check-nx769j-cdc-provider.py',
        'package/usb/Nx769jCdc.c','package/usb/Nx769jObserverClient.inc',
        'package/usb/Nx769jObserverUsb.h','package/usb/Nx769jEarlyConsole.h']
    result={'device':'NX769J','os':'ios-27.0.1-24A446','hardware_qualified':False,
        'recipe':str(recipe),'recipe_sha256':hashlib.sha256(recipe.read_bytes()).hexdigest(),
        'cases':cases,'strict_compile':strict,'source_sha256':{p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in sources}}
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    return result


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--tree',type=Path,required=True)
    cli.add_argument('--out',type=Path,required=True)
    args=cli.parse_args();check(args.tree,args.out)
