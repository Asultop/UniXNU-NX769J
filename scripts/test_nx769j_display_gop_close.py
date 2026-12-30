"""Exercise the Resident terminal offer path without mapping a display or GPU."""
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
DISPLAY = ROOT / 'package/display'
GPU = ROOT / 'package/gpu'
PATCH = ROOT / 'patches/drivers/Adreno740/nx769j-zzzzzzzzzzzzzzzzzzzzzz-ios27-gop-close.patch'
PROFILE = dict(NX769J_GOP_CLIENT_CLOSE='1', NX769J_RESIDENT_DIRECT='1',
               XNU_RESIDENT_IO='1', XNU_RESIDENT_DRIVERS='1', NX769J_METAL_PROFILE='r272',
               UNIXNU_IPSW_BUILD='24A446', UNIXNU_IOS_VERSION='27.0')


STUB = r"""
#include <cassert>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <thread>
#include "Nx769jGopClient.h"
#include "Nx769jCpTiming.h"
#include "Nx769jFrameCost.h"
#define NX769J_GOP_CLIENT_CLOSE 1
using IOReturn=int;
using task_t=void *;
enum {kIOReturnNotReady=-1,kIOReturnAborted=-2,kIOReturnBadArgument=-3,NGP_METHOD_WAIT_SWAP=2};
struct NGPWait { unsigned ms; };
struct NGPSwap { uint64_t sequence; };
struct GpuStamp { uint64_t sequence; uint32_t gpuUs,valid; };
static nx769j_cp::Slots gcCp;
static nx769j_cost::Gate frameCosts;
static nx769j_handoff::Owner nxGopOwner;
static unsigned askedSlot,completedSlot,reservedSlot,slotBusy;
static uint64_t issuedSequence,nxRetiredSequence,gcSequence;
static uint32_t nxRetiredTicket,step;
static unsigned disabled,notifications,reported,checks;
static bool held;
static int channel,other,task,swap;
static task_t compositor=&task;
static task_t current_task(){return &task;}
static int proc_selfpid(){return 22;}
static int32_t nx769j_presenter_pid(){return 22;}
static void IOLockLock(int){assert(!held);held=true;}
static void IOLockUnlock(int){assert(held);held=false;}
static void nxCompleteOffer(void *display,int status,bool closed){
    assert(display==&swap && status==kIOReturnAborted && closed && !held);
    ++notifications;
}
static void IOLog(const char *){assert(!held);++reported;}
static uint64_t native_gop_gpu_abandoned;
struct Ref {int count=1; void release(){assert(!held && count==1);--count;}};
#define OSSafeReleaseNULL(p) do {if(p){(p)->release(); (p)=nullptr;}}while(0)
struct NativeGOPPresenter {
    bool online=true,gpuClient=true;
    int gate=1;
    struct {bool offered,delivered; uint64_t sequence; void *display; Ref *memory,*map;} swap{};
#include "Nx769jClosedOffer.inc"
};
static NativeGOPPresenter *residentPresenter;
#define OSDynamicCast(t,x) (x)
static IOReturn native_gop_handoff_call(uint32_t,task_t,const void *,size_t,void *,size_t){
    return 44;
}
enum {Good, WrongSlot,Mapping,NoTicket,BadTicket,TimingOnly,WrongSeq,AlreadyDone,
      Outstanding,Changing,NoIdle,NoQuery,InvalidQuery,WrongIdle,OldIdle,Wrapped,
      OtherDisplay,Replaced,NotOffered,StillOnline,NotDelivered,NotDeliveredIssued,
      NotDeliveredAsked,Staged,StaleStamp,ForeignCP,Offline,Count};
static bool nx769j_display_idle(uint32_t *out){
    *out=step==OldIdle?15:step==Changing && checks?19:17;
    ++checks;
    return step!=NoIdle;
}
static bool native_adreno_fences_detail(uint32_t *submitted,uint32_t *retired,uint32_t *detail){
    assert(!held);
    *submitted=step==WrongIdle?19:step==OldIdle?15:17;
    *retired=step==Outstanding?15:*submitted;
    detail[2]=step==InvalidQuery?3:2;
    return step!=NoQuery;
}
"""

CASES = r"""
static void check(unsigned which) {
    step=which;
    checks=notifications=reported=disabled=0;
    native_gop_gpu_abandoned=0;
    nxGopOwner={};
    NativeGOPPresenter p;
    residentPresenter=&p;
    NGPWait in={500}; NGPSwap out{};
    auto call=[&](const void *client,task_t t=&task){
        return nx769j_gop_client_call(client,2,t,&in,sizeof(in),&out,sizeof(out));
    };
    assert(call(&other,&channel)==kIOReturnNotReady);
    nx769j_gop_client_closed(&other);
    assert(!nxGopOwner.closed() && call(&channel)==44 && call(&other)==kIOReturnNotReady);
    nx769j_gop_client_closed(&other);
    assert(!nxGopOwner.closed() && !disabled);
    const bool unissued=step==NotDelivered || step==NotDeliveredIssued || step==NotDeliveredAsked;
    Ref mem,map;
    p.swap={true,!unissued,87,&swap,&mem,unissued?nullptr:&map};
    reservedSlot=step==Staged?0:2;
    askedSlot=unissued?(step==NotDeliveredAsked?2:0):step==WrongSlot?3:reservedSlot;
    completedSlot=step==AlreadyDone?2:0;
    slotBusy=step==Mapping;
    issuedSequence=unissued?(step==NotDeliveredIssued?87:0):87;
    frameCosts.issue(issuedSequence);
    gcSequence=issuedSequence;
    nxRetiredSequence=0;
    nxRetiredTicket=0;
    gcCp={};
    if(!unissued && step!=NoTicket) {
        gcCp.put(87,step==ForeignCP?41:22,17,17,31,100,2000);
        GpuStamp stamp{87,step==BadTicket?18u:17u,step==TimingOnly?1u:5u};
        assert(!endCounters(stamp));
        if(step==StaleStamp) nxRetiredSequence=86;
        if(step==Wrapped) gcCp.put(89,22,81,81,31,100,2000);
        if(step==WrongSeq) issuedSequence=86;
    }
    // The owner is still open. A timeout, an error or an unrelated close
    // cannot consume any part of this frame.
    nxRetireClosedOffer();
    assert(!notifications && mem.count && map.count && p.swap.offered);
    if(step==StillOnline)return;
    nx769j_gop_client_closed(&channel);
    nx769j_gop_client_closed(&channel);
    assert(!disabled && !p.gpuClient && nxGopOwner.closed());
    assert(call(&channel)==kIOReturnNotReady && call(&other)==kIOReturnNotReady);
    assert(!notifications && p.swap.offered && mem.count && map.count);
    if(step==OtherDisplay) p.swap.display=&other;
    if(step==Replaced) ++p.swap.sequence;
    if(step==NotOffered) p.swap.offered=false;
    if(step==Offline) p.online=false;
    const auto issued=issuedSequence;
    nxRetireClosedOffer();
    bool ok=step==Good || step==NotDelivered || step==Staged;
    if(!ok) {
        assert(!notifications && !reported && !native_gop_gpu_abandoned);
        assert(mem.count && map.count && issuedSequence==issued);
        // A later retirement may complete this same transaction, never a retry.
        if(step!=Outstanding && step!=Changing && step!=NoIdle && step!=Mapping)return;
        step=Good;slotBusy=0;
        nxRetireClosedOffer();
    }
    assert(!p.swap.offered && !mem.count && map.count==int(unissued));
    assert(!issuedSequence && notifications==1 && reported==1 && native_gop_gpu_abandoned==1);
    nxRetireClosedOffer();
    assert(notifications==1 && !held);
}

int main(){
    for(unsigned i=0;i<Count;++i)check(i);
    for(unsigned i=0;i<128;++i) {
        nx769j_handoff::Calls calls;
        assert(calls.enter() && calls.enter());
        std::atomic<unsigned> final{0};
        std::thread last([&]{if(calls.leave())++final;});
        assert(!calls.close() && !calls.close() && !calls.enter());
        if(calls.leave())++final;
        last.join();
        assert(final==1 && !calls.enter() && !calls.close());
    }
    nx769j_handoff::Calls empty;
    assert(empty.close() && !empty.enter() && !empty.close());
    printf("terminal cases=%u close races=128\n",unsigned(Count));
}
"""


def harness():
    presenter = (DISPLAY / 'Nx769jResidentPresenter.cpp').read_text(encoding='utf-8')
    start = presenter.index('// Both AGX open types')
    end = presenter.index('\n#endif\nstatic uint64_t presentFirstTicks', start)
    code = presenter[start:end]
    source = (DISPLAY / 'Nx769jGpuPresenter.inc').read_text(encoding='utf-8')
    start = source.index('IOReturn endCounters(GpuStamp sample)')
    stop = source.index('    const uint64_t ticks=', start)
    return STUB + source[start:stop] + '    return 0;\n}\n' + code + CASES


class GopCloseTests(unittest.TestCase):
    def test_terminal_claim_and_retirement(self):
        compiler = os.getenv('CXX') or shutil.which('clang++') or shutil.which('g++')
        if not compiler:
            self.skipTest('C++17 compiler required')
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'close.exe'
            subprocess.run([compiler, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-pthread',
                            *shlex.split(os.getenv('CXXFLAGS', '')), '-UNDEBUG', '-I', str(DISPLAY),
                            '-I', str(GPU), '-x', 'c++', '-', '-o', str(exe)],
                           input=harness(), text=True, check=True)
            subprocess.run([str(exe)], check=True, timeout=10)

    def test_synchronized_build_scope(self):
        target = types.SimpleNamespace(IOS_VERSION='27.0', TRIPLE='arm64e-apple-ios27.0', check_object=None)
        with patch.dict(os.environ, PROFILE, UNIXNU_DEVICE=str(ROOT)), \
                patch.dict(sys.modules, kernel_target=target), patch.object(sys, 'path', sys.path.copy()):
            build = runpy.run_path(str(ROOT / 'scripts/build-nx769j-gpu.py'))
            display = runpy.run_path(str(ROOT / 'scripts/build-nx769j-native-display.py'))
            select = display['client_close_enabled']
            self.assertTrue(build['client_close_enabled']() and select('1'))
            for name in PROFILE:
                with self.subTest(name=name), patch.dict(os.environ, {name: 'invalid'}):
                    with self.assertRaises(ValueError):
                        select(os.environ['NX769J_RESIDENT_DIRECT'])
                    version = os.environ['UNIXNU_IOS_VERSION']
                    with patch.dict(build['client_close_enabled'].__globals__, IOS_VERSION=version), \
                            self.assertRaises(ValueError):
                        build['client_close_enabled']()
            for enabled in ('0', '1'):
                with patch.dict(os.environ, NX769J_GOP_CLIENT_CLOSE=enabled), \
                        patch.object(subprocess, 'run') as run:
                    build['patch_historical_adreno'](ROOT, False)
                    patches = [Path(c.args[0][-1]) for c in run.call_args_list]
                    self.assertEqual(patches.count(PATCH), int(enabled))
                    self.assertEqual(select('1'), enabled == '1')

    def test_no_close_under_gpu_lock(self):
        source = PATCH.read_text(encoding='utf-8')
        close = source.index('if(!status && handoffCalls_.close())')
        self.assertLess(source.index('IOLockUnlock(g.lock);'), close)
        self.assertLess(close, source.index('if(!status)terminate();'))
        self.assertLess(source.index('if(!handoffCalls_.enter())'), source.index('reply=nx769j_gop_client_call'))
        self.assertLess(source.index('reply=nx769j_gop_client_call'), source.index('if(handoffCalls_.leave())'))


if __name__ == '__main__':
    unittest.main()
