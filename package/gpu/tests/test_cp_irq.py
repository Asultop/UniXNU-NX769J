#!/usr/bin/env python3
"""Replay the selected CP interrupt, Fence and drain paths with modeled hardware."""
from hashlib import sha256
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile

here = Path(__file__).resolve().parent
root = Path(sys.argv[1]).resolve()
cpu = root / 'irq-cpu'
gpu = root / 'gpu'
c = json.loads((cpu/'record.json').read_bytes())
g = json.loads((gpu/'gpu-build.json').read_bytes())
assert c['cp_irq'] and g['cp_irq'] and g['cp_irq_intid'] == 332
assert c['staged_sha256'] == sha256((cpu/'ArmCpu.cpp').read_bytes()).hexdigest()
assert g['cp_irq_source_sha256'] == sha256((here.parent/'Nx769jCpIrq.inc').read_bytes()).hexdigest()
arm = (cpu/'ArmCpu.cpp').read_text()
pub = (gpu/'adreno740/NativeAdrenoPublish.cpp').read_text()
assert 'w->nxGeneration' in pub and 'thread_wakeup(event_t(w))' in pub
assert 'nx_irq::stopLocked(nx_irq::Recovery)' in pub and 'nx_irq::install();' in pub
assert pub.index('nx_irq::stopLocked(nx_irq::Recovery)') < pub.index('g.submit->recover(')
assert pub.index('g.submit->finishRetireCompleted(batch)') < pub.index('woken+=wakeReadyWaitersLocked()')
with tempfile.TemporaryDirectory() as folder:
    out = Path(folder)
    source = arm[arm.index('static constexpr uint32_t kNxGpuSpi'):arm.index('extern "C" uint64_t armcpu_spi_count')]
    source = source.replace('__asm__ volatile ("mrs %0, mpidr_el1" : "=r" (mpidr));', 'mpidr=host.mpidr;')
    (out/'arm-model.inc').write_text(source.replace('__asm__ volatile ("dsb sy" ::: "memory");','barrier();'))
    (out/'pass-model.inc').write_text(pub[pub.index('static uint32_t wakeReadyWaitersLocked()'):pub.index('void fencePass(bool periodic)')])
    start = pub.index('    if(method==NativeAdrenoMethodWaitFence && connection->live_')
    end = pub.index('    } else {\n        /*',pub.index('        nx769j_note_wait_result(status,timeout_us,waited);',start))
    (out/'wait-model.inc').write_text(pub[start:end]+'    }\n')
    for extra in ([], ['-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie']):
        command = [os.environ.get('CXX','g++'),'-std=c++17','-Wall','-Werror','-O1','-g',
                   '-I'+str(out),'-I'+str(here.parent),*extra,str(here/'CpIrq.cpp'),'-o',str(out/'test')]
        subprocess.run(command, check=True)
        subprocess.run([out/'test'],check=True)
