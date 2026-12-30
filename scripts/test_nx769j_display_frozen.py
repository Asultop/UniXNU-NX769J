"""Compare the R370 presenter with the separate R376 fence retry experiment."""
from hashlib import sha256
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

DISPLAY = Path(__file__).resolve().parents[1] / "package/display"
STUBS = r"""
#include "Nx769jResidentFence.h"
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <mutex>
#include <thread>
#define NX769J_GOP_MAINLINE 1
#define NX769J_RESIDENT_DIRECT 1
using IOLock = std::mutex;
static IOLock watch, gate, gpu;
static IOLock *IOLockAlloc() {return &watch;}
static void IOLockFree(IOLock *) {assert(false);}
static void IOLockLock(IOLock *p) {p->lock();}
static void IOLockUnlock(IOLock *p) {p->unlock();}
static bool IOLockTryLock(IOLock *p) {return p->try_lock();}
static void IOLockWakeup(IOLock *,void *,bool) {assert(false);}
extern "C" {
#include "Nx769jFenceWake.inc"
}
static void (*callback)(void *);
static void *cookie;
static unsigned armCount;
static uint32_t lastFence;
static const auto owner = std::this_thread::get_id();
static std::atomic<bool> signalSent, releaseGpu, unlocked;
static bool raceAtArm;
extern "C" void native_adreno_register_display_wake(void (*cb)(void *),void *ctx) {
    callback = cb; cookie = ctx;
}
extern "C" void native_adreno_arm_display_watch(uint32_t,uint32_t,uint32_t fence,bool surf) {
    assert(fence && !surf && callback);
    lastFence = fence; ++armCount;
}
extern "C" void native_adreno_disarm_display_watch() {
    if (raceAtArm && nxWakeState == NxAwaitUnlock) {
        raceAtArm = false;
        releaseGpu = true;
        while (!unlocked) std::this_thread::yield();
    }
}
struct IOInterruptEventSource {
    std::atomic<unsigned> signals{0};
    void interruptOccurred(void *,void *,int) { ++signals; }
};
struct {
    bool requested=true, disabled=false, paused=false, restoring=false, live=true;
    bool modeReady() {return live;}
} direct;
struct {bool input=false;} swap;
static IOLock *producerGate=&gate;
static bool producerSignalled;
static nx769j_resident::Producer producer{};
static uint32_t submitted, retired, fault;
static unsigned reads;
static bool native_adreno_fences_detail(uint32_t *s,uint32_t *r,uint32_t *d) {
    assert(owner == std::this_thread::get_id());
    ++reads;
    if (!gpu.try_lock()) {d[2]=1;return false;}
    *s=submitted; *r=retired; d[2]=fault ? 3 : 2;
    gpu.unlock();
    return !fault;
}
static bool nx769j_display_idle(uint32_t *) {
    assert(owner == std::this_thread::get_id());
    return false;
}
"""

CASES = r"""
int main() {
    nxRegisterDisplayWake(signalProducer,producerGate);
    assert(callback && cookie==&watch);
    constexpr uint64_t q=171013920;
    for (unsigned test=0;test<16;++test) {
        IOInterruptEventSource event, other;
        signalSent=false; releaseGpu=false; unlocked=false; raceAtArm=false;
        direct={}; swap={}; fault=0;
        const uint32_t target = test==10 ? UINT32_MAX : 24;
        producer={target,true,true};
        submitted=test==10 ? 3 : 27;
        retired=target;
        producerWake={&event,q};
        nxArmDisplayWatch(target);
        assert(lastFence==target && armCount==test+1);
        if (test==9) producer.captured=false;
        if (test==11) producer.target=0;
        const bool early = test!=12 && test!=13;
        if (test==12) retired=target-1;
        if (test==13) fault=1;
        if (test==1) raceAtArm=true;
        if (test==6) direct.live=false;
        const auto start=reads;
        std::thread sender([&] {
            // Adreno can invoke checkDisplayWatch(false) while holding its own lock.
            if (early) gpu.lock();
            callback(cookie); callback(cookie);
            signalSent=true;
            while (!releaseGpu) std::this_thread::yield();
            if (early) gpu.unlock();
            nx769j_display_progress(0);
            nx769j_display_progress(0);
            unlocked=true;
        });
        while (!signalSent) std::this_thread::yield();
        assert(reads==start && event.signals==1);
        assert(!nx769j_resident_producer_retry(&other));
        const auto first=nx769j_resident_producer_retry(&event);
        assert(producer.target==(test==11 ? 0u : target));
        assert(producer.captured==(test!=9));
#ifdef NX_FROZEN_CONTROL
        assert(!first && !producerWake.event && nxWakeState==NxOff);
        raceAtArm=false;
#else
        assert(first==(test==1 ? q : 0));
        const bool armed=test!=1 && test!=6 && test!=9 && test!=11 && test!=12 && test!=13;
        assert(bool(producerWake.event)==armed);
        assert(nxWakeState==(armed ? NxAwaitUnlock : NxOff));
        if (test==2) {nxDisarmDisplayWatch();producerWake={};} // regular tick wins
#endif
        releaseGpu=true;sender.join();
        if (test==3) retired=target-1;
        if (test==4) fault=1;
        if (test==5) swap.input=true;
        if (test==7) direct.paused=true;
        if (test==8) direct.restoring=true;
        if (test==14) direct.disabled=true;
        if (test==15) {
            // A new owner has the GPU lock when the unlock hint arrives.
            signalSent=false; releaseGpu=false;
            sender=std::thread([&]{
                gpu.lock();signalSent=true;
                while (!releaseGpu) std::this_thread::yield();
                gpu.unlock();nx769j_display_progress(0);
            });
            while (!signalSent) std::this_thread::yield();
        }
        const auto next=nx769j_resident_producer_retry(&event);
        if (test==15) {releaseGpu=true;sender.join();}
#ifdef NX_FROZEN_CONTROL
        assert(!next && event.signals==1);
#else
        assert(next==((test==0 || test==10) ? q : 0));
        assert(event.signals<3);
#endif
        assert(!producerWake.event && nxWakeState==NxOff);
        assert(!nx769j_resident_producer_retry(&event));
        assert(producer.target==(test==11 ? 0u : target));
        assert(producer.captured==(test!=9));
        nx769j_display_progress(target);
        assert(!nx769j_resident_producer_retry(&event));
        if (!test) printf("Held GPU lock during callback, eligible retries after unlock %d\n",next!=0);
    }
#ifndef NX_FROZEN_CONTROL
    assert(frozenBusy==11 && frozenImmediate==1 && frozenProved==2);
    printf("hints=%u busy=%u immediate=%u follow=%u proved=%u\n",
           frozenHints,frozenBusy,frozenImmediate,frozenFollow,frozenProved);
#endif
    nxDisarmDisplayWatch();
    assert(nxWakeState==NxOff);
    nxRegisterDisplayWake(nullptr,producerGate);
}
"""

def build(directory=DISPLAY, control=False):
    source = directory/"Nx769jResidentPresenter.cpp"
    text = source.read_text()
    if not control:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)/source.name
            dest.write_text(text)
            subprocess.run(['patch', '--batch', '--forward', '--fuzz=0', '--quiet', dest],
                           input=(directory/"Nx769jFrozenRetry.patch").read_bytes(), check=True)
            text = dest.read_text()
            if sha256(text.encode()).hexdigest() != '44233a86b283e5e8074a1e6d90937245c92aa277df29f3f016b21c660f2a92cf':
                raise ValueError('Unexpected R376 presenter')
    def part(start,end):
        i=text.index(start)
        return text[i:text.index(end,i)]
    state = part("struct ProducerWake", "#if NX769J_DISPLAY_TICKET_AUDIT")
    signal = part("static void signalProducer(", "// Retry short waits")
    retry = part('extern "C" uint64_t nx769j_resident_producer_retry(', 'extern "C" uintptr_t nx769j_resident_capture(')
    with tempfile.TemporaryDirectory() as temp:
        src=Path(temp)/"probe.cpp"
        src.write_text(STUBS+state+signal+retry+CASES)
        exe=src.with_suffix(".exe")
        subprocess.run([os.getenv("CXX","c++"),"-std=c++17","-O2","-Wall","-Wextra","-Werror",
                        "-pthread",*shlex.split(os.getenv("CXXFLAGS","")),"-UNDEBUG",
                        *(["-DNX_FROZEN_CONTROL=1"] if control else []),
                        "-I",str(directory),str(src),"-o",str(exe)],check=True)
        subprocess.run([str(exe)],timeout=20,check=True)


class Frozen(unittest.TestCase):
    def test_retirement_while_gpu_lock_is_held(self):
        build(control=True)
        build()


if __name__=="__main__":
    unittest.main()
