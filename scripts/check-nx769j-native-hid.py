#!/usr/bin/env python3
"""Compile the real NX769J NativeHidInput source against the exact XNU C++ record."""
import argparse,json,shutil,subprocess,tempfile
from pathlib import Path
import runpy,sys
ROOT=Path(__file__).resolve().parents[1]
def main(tree,out):
    tree=tree.resolve();out.mkdir(parents=True,exist_ok=False);sys.path.insert(0,str(tree/'scripts'))
    recipe=tree/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
    record=json.loads(recipe.read_text().strip().rstrip(','))
    compiler=runpy.run_path(str(ROOT/'scripts/build-nx769j-battery.py'))['compile_command']
    with tempfile.TemporaryDirectory(dir=out,prefix='hid-headers-') as temp:
        temp=Path(temp)
        for directory,name in [('IOHIDFamily','hid'),('IOHIDSystem/IOKit/hidsystem','hidsystem')]:
            dst=temp/'IOKit'/name;dst.mkdir(parents=True)
            for src in sorted((tree/'refer/IOHIDFamily'/directory).glob('*.h')):shutil.copyfile(src,dst/src.name)
        graphics=temp/'IOKit/graphics';graphics.mkdir(parents=True)
        shutil.copyfile(ROOT/'package/hid/IOGraphicsTypes.h',graphics/'IOGraphicsTypes.h')
        dk=temp/'HIDDriverKit';dk.mkdir()
        (dk/'IOHIDDevice.h').write_text('#pragma once\n#define IOHIDDevice_Methods virtual kern_return_t Dispatch(const IORPC rpc) APPLE_KEXT_OVERRIDE;\n#define IOHIDDevice_KernelMethods\n')
        obj=out/'NativeHidInput.o'
        command=compiler(record,obj,ROOT/'package/keys/NativeHidInput.cpp',tree)+['-I',str(temp),'-I',str(tree/'.cache/fakeroot/usr/include'),'-idirafter',str(tree/'.cache/fakeroot/System/Library/Frameworks/Kernel.framework/Versions/A/PrivateHeaders'),'-DNX769J_HID_27=1','-Wno-missing-field-initializers']
        subprocess.run(command,cwd=record['directory'],check=True)
    print('NativeHidInput arm64e object:',obj)
if __name__=='__main__':
    c=argparse.ArgumentParser();c.add_argument('--tree',type=Path,required=True);c.add_argument('--out',type=Path,required=True);a=c.parse_args();main(a.tree,a.out)
