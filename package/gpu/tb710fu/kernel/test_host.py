#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Replay active TB stages. No device, kernel boot or external network access."""
import argparse, hashlib, json, os, subprocess, tempfile
from pathlib import Path
HERE=Path(__file__).resolve().parent
def extract(text,begin,end):
    if text.count(begin)!=1:raise ValueError(begin)
    i=text.index(begin)
    j=text.index(end,i)
    return text[i:j]
def checked(p,sha):
    if hashlib.sha256(p.read_bytes()).hexdigest()!=sha:raise ValueError(str(p)+' changed')
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('gpu',type=Path)
    o=p.parse_args().gpu.resolve()
    rec=json.loads((o/'gpu-build.json').read_text())
    checked(o/'nx/Tb710fuA750Driver.cpp',rec['tb_driver_sha256'])
    checked(o/'Tb710fuA750Driver.o',rec['tb_driver_object_sha256'])
    checked(o/'libNX769JGpu.a',rec['cp_irq_archive_sha256'])
    code=(o/'nx/Tb710fuA750Driver.cpp').read_text()
    with tempfile.TemporaryDirectory() as d:
        d=Path(d)
        (d/'extents.inc').write_text(extract(code,'constexpr GmuExtent kGpuKernelExtents[]','void *gGpuKernelCpu'))
        (d/'cp.inc').write_text(extract(code,'IOReturn initializeCp(bool','IOReturn gpuRestartHandler('))
        vm=extract(code,'NativeAdrenoMemory gProbeBo;', 'static IOReturn stagePublishGraphics(')
        if vm.count('__builtin_arm_dsb(0xf);')!=1:raise ValueError('Expected exactly one acquire barrier')
        (d/'vm.inc').write_text(vm.replace('__builtin_arm_dsb','hostBarrier'))
        (d/'run.inc').write_text(extract(code,'static bool runToTarget()','\n}\n}\n}\n')+'\n}\n')
        for flags in [[],['-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie']]:
            cmd=[os.getenv('HOST_CXX','g++'),'-std=c++17','-g','-O1','-Wall','-Wextra','-Werror','-pthread',
                 '-I'+str(d),'-I'+str(o/'nx'),'-I'+str(o/'package/Tb710fuA750'),'-I'+str(o/'adreno740'),
                 *flags,str(HERE/'Host.cpp'),'-o',str(d/'host')]
            subprocess.run(cmd,check=True)
            subprocess.run([d/'host'],check=True,timeout=40)
if __name__=='__main__':main()

