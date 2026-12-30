"""Check final-reset GPU parking and the pinned common submit gates."""
import io
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
HOST = r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#define NX769J_RESIDENT_IO 1
#define NX769J_PACK_MODULE 1
#ifndef NX769J_ORDERLY_EDL
#define NX769J_ORDERLY_EDL 0
#endif
static bool finalReset=true, locked, neverLock, stallClock;
static unsigned retries, samples;
static uint64_t now=123*1000000ull;
extern "C" int nx769j_driver_resetting(void){return finalReset;}
extern "C" int nx769j_resident_gpu_probe(){return 1;}
extern "C" int nx769j_resident_gpu_power(){return 1;}
extern "C" int nx769j_resident_gpu_smmu(){return 1;}
extern "C" int nx769j_resident_gpu_firmware(){return 1;}
extern "C" int nx769j_resident_gpu_command(){return 1;}
extern "C" int nx769j_resident_gpu_publish(){return 1;}
#if NX769J_ORDERLY_EDL
using IOReturn=int;
enum {kIOReturnSuccess=0,kIOReturnTimeout=1,kIOReturnIOError=2};
static uint64_t mach_absolute_time(){return now;}
static void absolutetime_to_nanoseconds(uint64_t ticks,uint64_t *ns){*ns=ticks;}
static int gate;
static bool IOLockTryLock(int *l) {
    assert(l==&gate && !locked);++samples;
    if(neverLock || samples<=retries)return false;
    return locked=true;
}
static void IOLockUnlock(int *l){assert(l==&gate && locked);locked=false;}
static void IOSleep(unsigned delay){assert(delay==1 && !locked);if(!stallClock)now+=1000000;}
struct Clock {uint64_t (*now_us)(void *);};
static uint64_t ticks(void *){return now/1000;}
struct Vm {bool bad;bool poisoned(){return bad;}} vm;
struct Ring {
    unsigned latest=17, pending=0;
    bool bad=false, fault=false;
    bool poisoned(){return bad;}
    uint32_t lastSubmitted(){return latest;}
    IOReturn idle(const Clock *,unsigned delay){
        assert(locked && !delay);
        if(fault)return kIOReturnIOError;
        if(pending){--pending;return kIOReturnTimeout;}
        return 0;
    }
} ring;
extern "C" bool nx769j_gpu_admission_closed(void);
struct Submit {
    unsigned issued=17, prefix=17, hardware=17, jobs=2, holds=2, polls=0;
    bool bad=false, dual=false, stuck=false, corrupt=false, slow=false, unknown=false;
    bool poisoned(){return bad;}
    bool preemption(){return dual;}
    Vm *defaultVm(){return &vm;}
    IOReturn retireCompleted(){
        assert(locked && nx769j_gpu_admission_closed());
        ++polls;
        if(slow)now+=600000000;
        if(corrupt)return kIOReturnIOError;
        if(!stuck && jobs){--jobs;--holds;}
        return 0;
    }
    unsigned outstanding(){return jobs;}
    bool fenceProgress(uint32_t *s,uint32_t *r,uint32_t *detail){
        assert(locked && !jobs && !holds);
        *s=issued;*r=prefix;detail[0]=hardware;detail[1]=0;return !unknown;
    }
} submit;
static struct {
    bool published=true;int *lock=&gate;Vm *vm=&::vm;Ring *ring=&::ring;
    Submit *submit=&::submit;Clock clock{ticks};
} g;
#include "Nx769jGpuDrain.inc"
#endif
#include "Nx769jGpuAdapter.cpp"
int main(int argc,char **argv) {
    assert(argc==2);
    auto mode=[&](const char *s){return !strcmp(argv[1],s);};
    unsigned stage=mode("partial")?NX_DRIVER_CONTROLLER:NX_DRIVER_READY;
    for(unsigned i=0;i<=stage;++i)assert(nx769j_pack_gpu_advance(nullptr,i,1000)==1);
    uint64_t deadline=5000;
    if(mode("rollback"))finalReset=false;
#if NX769J_ORDERLY_EDL
    assert(!nx769j_gpu_admission_closed());
    if(mode("pending"))submit.stuck=true;
    if(mode("lock"))neverLock=true;
    if(mode("clock"))neverLock=stallClock=true;
    if(mode("deadline"))deadline=124;
    if(mode("expired"))deadline=123;
    if(mode("late"))submit.slow=true;
    if(mode("poison"))ring.bad=true;
    if(mode("vm"))vm.bad=true;
    if(mode("submit"))submit.bad=true;
    if(mode("preempt"))submit.dual=true;
    if(mode("retire"))submit.corrupt=true;
    if(mode("uncertain"))submit.unknown=true;
    if(mode("hardware"))submit.hardware=16;
    if(mode("prefix"))submit.prefix=16;
    if(mode("ring"))ring.latest=18;
    if(mode("zero"))submit.issued=submit.prefix=submit.hardware=ring.latest=0;
    if(mode("hardware_error"))ring.fault=true;
    if(mode("busy"))ring.pending=9999;
    if(mode("retry")){retries=5;ring.pending=3;}
    if(mode("absent"))g.published=false;
#endif
    const int rc=nx769j_pack_gpu_quiesce(nullptr,stage,deadline);
    nx769j_gpu_state v{};assert(nx769j_gpu_state_snapshot(&v) && v.owned==3 && !locked);
#if NX769J_ORDERLY_EDL
    if(mode("ok") || mode("retry")) {
        assert(rc==NX_DRIVER_PARKED && v.phase==NX_GPU_PARKED && !submit.jobs && !submit.holds);
        assert(nx769j_gpu_admission_closed() && !ring.pending);
    } else {
        assert(!rc && v.phase==NX_GPU_DIRTY);
    }
    if(mode("rollback") || mode("partial"))assert(!nx769j_gpu_admission_closed() && !samples);
    if(mode("lock") || mode("clock") || mode("pending") || mode("busy"))
        assert(nx769j_gpu_admission_closed() && samples<=501);
    if(mode("pending") || mode("retire") || mode("lock"))assert(submit.holds==2);
    if(mode("deadline"))assert(now<=125000000);
#else
    assert(!rc && v.phase==NX_GPU_DIRTY);
#endif
}
'''


class Drain(unittest.TestCase):
    def test_adapter_and_real_drain(self):
        cc = os.environ.get('CXX') or shutil.which('clang++') or shutil.which('g++')
        if not cc:
            self.skipTest('host C++ compiler required')
        with tempfile.TemporaryDirectory() as folder:
            src, exe = Path(folder)/'drain.cpp', Path(folder)/'drain.exe'
            src.write_text(HOST)
            for mode in (0, 1):
                subprocess.run([cc, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-variable',
                                *shlex.split(os.getenv('CXXFLAGS', '')), '-UNDEBUG','-Wno-missing-field-initializers',
                                '-DNX769J_ORDERLY_EDL='+str(mode), '-I', ROOT/'package/gpu',
                                '-I', ROOT/'package/drivers', src, '-o', exe], check=True)
                cases = ('ok retry rollback partial pending lock clock deadline expired late poison vm submit '
                         'preempt retire uncertain hardware prefix ring zero hardware_error busy absent').split()
                for case in cases if mode else ['ok']:
                    with self.subTest(case=case, enabled=mode):
                        subprocess.run([exe, case], cwd=folder, check=True, timeout=4, stdout=subprocess.PIPE)

    def test_pinned_admission_and_recovery(self):
        if not os.getenv('NX769J_GPU_TREE'):
            self.skipTest('set NX769J_GPU_TREE to the resolved 24A446 tree')
        tree = Path(os.environ['NX769J_GPU_TREE'])
        repo = (tree/'components.toml').resolve().parent/'drivers/Adreno740'
        pin = json.loads((ROOT/'scripts/data/nx769j-adreno-inputs.json').read_text())['historical_r272']['adreno740_revision']
        raw = subprocess.check_output(['git', '-C', repo, 'archive', '--format=tar', pin])
        fake = SimpleNamespace(IOS_VERSION='27.0', TRIPLE='test', check_object=None)
        with patch.dict(os.environ, UNIXNU_DEVICE=str(ROOT), XNU_RESIDENT_IO='1', UNIXNU_IPSW_BUILD='24A446'), \
                patch.object(sys, 'path', sys.path[:]), patch.dict(sys.modules, kernel_target=fake), \
                tempfile.TemporaryDirectory() as folder:
            b = runpy.run_path(str(ROOT/'scripts/build-nx769j-gpu.py'))
            for mode in (False, True):
                out = Path(folder)/str(mode)
                with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
                    archive.extractall(out, filter='data')
                b['patch_historical_adreno'](out, False, True, True, orderly=mode)
                submit = (out/'NativeAdrenoSubmit.cpp').read_text()
                publish = (out/'NativeAdrenoPublish.cpp').read_text()
                client = (out/'NativeAdrenoUserClient.cpp').read_text()
                self.assertEqual('Nx769jGpuDrain.inc' in publish, mode)
                if not mode:
                    self.assertNotIn('nx769j_gpu_admission_closed', submit+publish+client)
                    continue
                check = 'nx769j_gpu_admission_closed()'
                self.assertIn(check, client[client.index('NativeAdrenoUserClient::submit('):
                                            client.index('if(request->wait_fence)')])
                self.assertIn(check, submit[submit.index('NativeAdrenoSubmit::submit(NativeAdrenoVm'):
                                            submit.index('IOReturn swept=retireCompleted();')])
                self.assertIn(check, submit[submit.index('NativeAdrenoSubmit::recover('):
                                            submit.index('restart(cookie,ring(0),hung)')])
                self.assertIn(check, publish[publish.index('static void nativeAdrenoHangcheck('):
                                             publish.index('g.submit->hangCheck(')])
                self.assertIn(check, publish[publish.index('AGXDeviceUserClient::mount('):
                                             publish.index('g.context->createVm(')])


if __name__ == '__main__':
    unittest.main()
