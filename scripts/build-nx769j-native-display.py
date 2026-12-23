#!/usr/bin/env python3
"""Build the resident NX769J touch/DPU provider archive from exact XNU records."""
import json, os, subprocess, sys
from pathlib import Path
import runpy
ROOT=Path(__file__).resolve().parents[1]
TREE=Path(os.environ.get('NX769J_DISPLAY_TREE') or ROOT).resolve()
DEVICE=Path(os.environ.get('UNIXNU_DEVICE') or ROOT)
IOREC=TREE/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT/IOPlatformExpert.cpo.json'
CREC=TREE/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json'
OUT=Path(os.environ.get('NX769J_DISPLAY_OUT') or TREE/'build/native-resident-display').resolve()

def main():
    if os.environ.get('XNU_RESIDENT_DRIVERS')!='1':
        return
    if not IOREC.is_file() or not CREC.is_file(): raise SystemExit('missing exact XNU compile records')
    record=json.loads(IOREC.read_text().strip().rstrip(','))
    sys.path.insert(0,str(TREE/'scripts'))
    compiler=runpy.run_path(str(ROOT/'scripts/build-nx769j-battery.py'))['compile_command']
    sources=[
        (DEVICE/'package/touch/GoodixBus.cpp',True),
        (DEVICE/'package/touch/GoodixTouch.cpp',True),
        (DEVICE/'package/display/Nx769jDpuSmmu.cpp',False),
        (DEVICE/'package/display/dpu/DpuQualifyProbe.cpp',False),
        (DEVICE/'package/display/Nx769jScanoutMode.cpp',False),
        (DEVICE/'package/display/Nx769jPanelRefresh.cpp',False),
        (DEVICE/'package/display/Nx769jResidentPresenter.cpp',False),
        (DEVICE/'package/drivers/Nx769jResidentIo.c',False),
        (DEVICE/'package/drivers/Nx769jResidentThermal.cpp',False),
        (DEVICE/'package/drivers/Nx769jPowerOwner.cpp',False),
        (DEVICE/'drivers/Unixnu-sm8650-common/kits/Sm8650Platform/Sm8650Gcc.c',False),
    ]
    OUT.mkdir(parents=True,exist_ok=True);objects=[]
    for source,goodix in sources:
        obj=OUT/(source.stem+'.o')
        use_record=record if source.suffix!='.c' else json.loads(CREC.read_text().strip().rstrip(','))
        if source.name=='Nx769jResidentIo.c':
            bsd=CREC.parents[2]/'bsd/DEVELOPMENT/bsd_init.o.json'
            use_record=json.loads(bsd.read_text().strip().rstrip(','))
        command=compiler(use_record,obj,source,TREE)+[
            '-I',str(TREE/'drivers/GopFramebuffer'),'-I',str(DEVICE/'package/drivers'),'-I',str(DEVICE/'package/display'),'-I',str(DEVICE/'package/display/dpu'),
            '-I',str(DEVICE/'package/touch'),'-I',str(DEVICE/'package/usb'),
            '-I',str(DEVICE/'drivers/Unixnu-sm8650-common/kits/Sm8650Platform'),
            '-I',str(TREE/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT'),
            '-mgeneral-regs-only','-mstrict-align','-Wno-missing-field-initializers']
        if source.suffix=='.cpp': command.append('-DXNU_NATIVE_LEGACY_DISPLAY=1')
        if goodix:command.append('-DNX769J_HID_27=1')
        if source.name=='Nx769jResidentIo.c': command.append('-DNX769J_RESIDENT_HID=1')
        subprocess.run(command,cwd=use_record['directory'],check=True);objects.append(obj)
    archive=OUT/'libNX769JDisplay.a'
    # Cached GNU archives may contain a long-name table. Appending Darwin
    # members does not convert that table and ld-classic can reject the whole
    # archive. Always create a fresh archive with exactly the current objects.
    archive.unlink(missing_ok=True)
    ar=['llvm-ar','--format=darwin','rcsD'] if os.environ.get('NX769J_DISPLAY_OUT') else ['xcrun','ar','rcs']
    subprocess.run([*ar,str(archive),*(str(x) for x in objects)],check=True)
    print(f'NX769J native display/touch archive: {archive}')

if __name__=='__main__':main()
