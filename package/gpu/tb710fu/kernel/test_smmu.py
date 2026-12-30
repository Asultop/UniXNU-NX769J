#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Candidate SMMU context, alias and bounded TTBR transition tests on a RAM array."""
from pathlib import Path
import argparse, hashlib, json, os, subprocess, tempfile

def once(text,src,dst):
    if text.count(src)!=1:raise ValueError('Unexpected fixture '+src)
    return text.replace(src,dst)

def exercise(kit,live,retries,d):
    mmio=(kit/'ArmSmmu4KMmio.c').read_text()
    mmio=once(mmio,'!defined(__aarch64__) || ','')
    mmio=once(mmio,'__asm__ volatile("dsb sy":::"memory")','__atomic_thread_fence(__ATOMIC_SEQ_CST)')
    (d/'host-mmio.c').write_text(mmio)
    test=(kit/'test_program.c').read_text()
    test=once(test,'static Fixture f;', 'static Fixture f;\nstatic unsigned mismatch_left,reads;')
    test=once(test,'*out=(at==f.cb+0x7f4 && f.timeout)?1:get32(at);return 0;',r'''
    *out=(at==f.cb+0x7f4 && f.timeout)?1:get32(at);
    if(at==f.cb+0x30) {
        ++reads;
        if(mismatch_left){--mismatch_left;*out^=1u<<14;}
    }
    return 0;''')
    test=once(test,'    for(unsigned spacing=0;spacing<2;++spacing) {',r'''
    for(unsigned switches=0;switches<2;++switches) {
        const unsigned budget=switches?TRANSITION_RETRIES:0;
        for(unsigned n=0;n<=33;++n) {
            ArmSmmu4KIo io=reset(0);
            config.upper=NULL;config.upper_tables=NULL;
            CHECK(ArmSmmu4KProgramDisabledContext(&io,f.bank,&config,4,&r)==ArmSmmu4KSuccess);
            config.ttbr0_switched=switches;
            f.event_count=f.calls=reads=0;
            mismatch_left=n;
            const ArmSmmu4KStatus result=ArmSmmu4KObserveOwnedContext(&io,f.bank,&config,&r);
            CHECK(result==(n<=budget?ArmSmmu4KSuccess:ArmSmmu4KStateMismatch));
            CHECK(reads==1+(n<budget?n:budget));
            no_writes();
            mismatch_left=0;
            f.event_count=f.calls=0;
            put32(f.cb+0x58,2);
            CHECK(ArmSmmu4KObserveOwnedContext(&io,f.bank,&config,&r)==ArmSmmu4KFault);
            no_writes();
        }
    }
    printf("PASS 68 transient and persistent TCR controls, 68 latched faults, switched budget=%u\n",TRANSITION_RETRIES);
    for(unsigned spacing=0;spacing<2;++spacing) {''')
    # The upstream fixture names its development host. This adapter is a
    # portable host build with a sequentially consistent fence instead of DSB.
    test=test.replace('direct AArch64 adapter memory checks','host-array adapter memory checks')
    (d/'host-program.c').write_text(test)
    def run(name,files,extra):
        exe=d/name
        args=[os.environ.get('HOST_CC','gcc'),'-std=c11','-O2','-Wall','-Wextra','-Werror',
              '-Wno-misleading-indentation','-fsanitize=address,undefined','-fno-sanitize-recover=all',
              '-no-pie','-I'+str(kit),*extra,*files,'-o',exe]
        subprocess.run(args,check=True)
        subprocess.run([exe],check=True,timeout=50)
    common=[kit/'ArmSmmu4KContext.c',kit/'ArmSmmu4KProgram.c']
    run('program',[*common,kit/'ArmSmmu4K.c',d/'host-mmio.c',d/'host-program.c'],['-DTRANSITION_RETRIES='+str(retries)+'u'])
    run('alias',[*common,kit/'ArmSmmu4KStreams.c',kit/'test_alias.c'],['-DARM_SMMU4K_ALIAS_SOURCE="'+str(live)+'"'])

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('gpu',type=Path)
    gpu=p.parse_args().gpu.resolve()
    info=json.loads((gpu/'gpu-build.json').read_text())
    sources={Path(f).name:Path(f) for f in info['active_inputs'] if Path(f).name.startswith('ArmSmmu4K')}
    for src in sources.values():
        if hashlib.sha256(src.read_bytes()).hexdigest()!=info['active_inputs'][str(src)]:raise ValueError('SMMU input changed')
    count={'83969cd874503e65997ff7639f7dcf3d0a92cd17':0,'caa70b01196ddc4c19f464076478aece48e1e389':32}[info['active_smmu']['revision']]
    with tempfile.TemporaryDirectory() as tmp:
        exercise(sources['ArmSmmu4KProgram.c'].parent,sources['ArmSmmu4KLive.c'],count,Path(tmp))
if __name__=='__main__':main()

