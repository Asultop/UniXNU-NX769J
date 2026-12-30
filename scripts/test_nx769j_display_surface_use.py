"""Exercise resident SwapEnd, copy retirement and IOSurface state ownership."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

DISPLAY = Path(__file__).resolve().parents[1] / 'package/display'

STUBS = r"""
#include "Nx769jSurfaceUse.h"
#include "Nx769jCopyTrace.h"
#include <cstdio>
#include "HoujiFrameQueue.h"
#include <cassert>
#include <cstring>
#include <thread>
#define NX769J_RESIDENT_IO 1
#define SWEET_FB_LAYERS 4
#define SWEET_FB_SWAP_REC_SIZE 0x46c
#define __unused __attribute__((unused))
using OSObject=void;
static unsigned posts;
struct IOInterruptEventSource {
    void interruptOccurred(void *, void *, int);
};
using IOReturn=int;
enum { kIOReturnSuccess, kIOReturnTimeout, kIOReturnBadArgument, kIOReturnNoResources,
       kIOReturnNotFound, THREAD_ABORTSAFE, THREAD_AWAKENED, Requested };
static bool locked;
void IOInterruptEventSource::interruptOccurred(void *,void *,int) {assert(!locked);++posts;}
static uint64_t nx_idle_dispatches;
struct IOLock {};
static void IOLockLock(IOLock *) { assert(!locked); locked=true; }
static void IOLockUnlock(IOLock *) { assert(locked); locked=false; }
static unsigned wakes;
static uint64_t expectedAtWake;
struct SweetSurface {
    uint32_t id;
    unsigned retained = 0;
    uint64_t use = 0;
    volatile uint64_t *sharedUse() { return &use; }
    void release() { assert(!locked && retained); --retained; }
};
static SweetSurface a{1}, b{2};
static void IOLockWakeup(IOLock *,void *,bool) {
    assert(locked && a.use==expectedAtWake && a.retained);
    ++wakes;
}
static int IOLockSleepDeadline(IOLock *,void *,uint64_t,int) { assert(locked); return 0; }
static SweetSurface *sweet_surface_copy(unsigned id) {
    assert(!locked);
    SweetSurface *s=id==1?&a:id==2?&b:nullptr;
    if(s) ++s->retained;
    return s;
}
struct SweetSurfaceRef { SweetSurface *surface; nx769j_use::Client use{}; };
struct OSArray {
    SweetSurfaceRef *ref;
    unsigned getCount() const { return 1; }
    void *getObject(unsigned) const { assert(locked); return ref; }
};
static uint64_t houji_surface_use_stats[6]{};
static uint32_t get32(const uint8_t *p, unsigned off) {
    uint32_t v; memcpy(&v,p+off,4); return v;
}
static bool nx769j_is_current_presenter() { return true; }
static uint32_t native_adreno_present_capture_fence() { assert(!locked); return 0; }
static void nanoseconds_to_absolutetime(uint64_t v,uint64_t *t) { *t=v; }
static uint64_t mach_absolute_time() { static uint64_t now; return ++now; }
static uint32_t token = 77;
static bool physical;
static bool nx769j_producer_snapshot(uint64_t *when,uint64_t *jobs,uint64_t *cp) {
    assert(!locked);
    *when=1; *jobs=99; *cp=12345678;
    return true;
}
static uint64_t houji_fb_waits,houji_fb_wait_blocked,houji_fb_wait_timeout;
static uint32_t nx769j_ui_trace_active() { return token; }
static bool nx769j_touch_busy() { return physical; }
static void absolutetime_to_nanoseconds(uint64_t t,uint64_t *ns) { *ns=t*1000; }
static uint64_t houji_fb_queue_full,houji_fb_queue_peak,sweet_fb_swap_count,houji_fb_copy_wakes;
static uint64_t houji_fb_retired,houji_fb_copy_worker_ticks,houji_fb_copy_worker_max_ticks;
static unsigned captureState;
static void *capturePanel;
static void captureIfRequested(void *) {}
static unsigned polls;
using FlipAction=nx769j_resident::FlipAction;
static FlipAction action;
static uint64_t nx_rechecks,nx_recheck_signals,nx_early_resumes;
static bool pendingCheck;
static int timerResult;
static uint64_t armedAt;
struct IOTimerEventSource {
    int wakeAtTime(uint64_t deadline) {
        assert(!locked);
        armedAt=deadline;
        return timerResult;
    }
};
static IOTimerEventSource timer, *nxFlipTimer=&timer;
static bool nx769j_resident_recheck_pending() { return pendingCheck; }
static uint64_t retryQueued;
static uint64_t nx769j_resident_producer_retry(IOInterruptEventSource *event) {
    assert(!locked && event);
    const auto queued=retryQueued;
    retryQueued=0;
    return queued;
}
static FlipAction nx769j_resident_flip_poll() {
    assert(!locked); ++polls;
    const auto result=action;
    action=FlipAction::None;
    return result;
}
"""

MOCK = r"""
struct AppleCLCD {
    nx769j_resident::CopyTrace fCopyTrace{};
    nx769j_resident::MotionWindow fMotion{};
    nx769j_resident::CopyCadence fCadence{};
    nx769j_resident::SwapStarts fStarts{};
    IOInterruptEventSource signal;
    IOInterruptEventSource *fCopyEvent=&signal;
    uint64_t fVsyncPeriod=100;
    uint32_t fFlushTicks=1;
    void pulse() { fCadence.tick(mach_absolute_time(), !fFrames.count()); }
    HoujiFrameQueue<HoujiDisplayFrame,2> fFrames;
    IOLock *fLock=nullptr;
    bool allow=false;
    IOReturn swap(const uint8_t *,uint64_t);
    IOReturn waitSwap(uint32_t,uint64_t);
    static void copyFired(OSObject *,IOInterruptEventSource *,int);
    static void flipFired(OSObject *,IOTimerEventSource *);
    bool direct=false;
    bool tickDuringPresent=false;
    bool present(const HoujiDisplayFrame &frame) {
        assert(!locked && frame.compositor && a.retained && uint32_t(a.use));
        if (tickDuringPresent) {
            tickDuringPresent=false;
            IOLockLock(fLock);
            pulse();
            IOLockUnlock(fLock);
        }
        if (allow && frame.queued) {
            fCopyTrace.prepared=mach_absolute_time();
            if (direct) { fCopyTrace.posted=true; return true; }
            fCopyTrace.copying=mach_absolute_time();
            fCopyTrace.stored=mach_absolute_time();
        }
        return allow;
    }
};
"""

CASES = r"""
int main() {
    AppleCLCD fb;
    SweetSurfaceRef left{&a}, right{&a};
    OSArray l{&left},r{&right};
    auto client=[](OSArray *p, bool up, unsigned group=0) {
        return houji_surface_use(nullptr,p,(void *)uintptr_t(1),up,(void *)uintptr_t(group));
    };
    auto submit=[&](uint32_t id,uint32_t other=0,unsigned layer=0) {
        uint8_t rec[SWEET_FB_SWAP_REC_SIZE]{};
        uint32_t first=1,mask=other?3:(1u<<layer);
        memcpy(rec+0x50,&id,4); memcpy(rec+0x54+4*layer,&first,4);
        if(other)memcpy(rec+0x58,&other,4);
        memcpy(rec+0x104,&mask,4);
        return fb.swap(rec,mach_absolute_time());
    };
    nx769j_resident::SwapStarts wraps{};
    wraps.begin(1,10); wraps.begin(33,11);
    assert(wraps.find(1,15)==0 && wraps.find(33,9)==0 && wraps.find(33,12)==11);
    wraps.accepted(1);
    assert(wraps.find(33,12)==11);
    wraps.accepted(33);
    assert(!wraps.find(33,15));
    wraps.begin(UINT32_MAX,12);wraps.begin(0,13);
    assert(wraps.find(UINT32_MAX,14)==12 && wraps.find(0,14)==13);
    assert(fb.waitSwap(0,0)==kIOReturnSuccess && !locked);
    fb.fStarts.begin(1,mach_absolute_time());
    constexpr uint64_t high=1ull<<32;
    assert(client(&l,true)==0 && client(&l,true,1)==0 && client(&r,true)==0);
    assert(client(&l,true,2)==kIOReturnBadArgument && a.use==high+2);
    assert(submit(1,99)==kIOReturnBadArgument && a.use==high+2 && !a.retained);
    b.use=UINT32_MAX;
    assert(submit(1,2)==kIOReturnNoResources && b.use==UINT32_MAX && !b.retained);
    assert(a.use==high+2 && !a.retained);
    b.use=0;
    assert(submit(1,1)==0 && a.use==high+4 && a.retained==2);
    assert(!fb.fFrames.front()->sourceId);
    assert(fb.fFrames.front()->begin && fb.fFrames.front()->end>fb.fFrames.front()->begin);
    assert(fb.fFrames.front()->jobs==99 && fb.fFrames.front()->cpTicks==12345678);
    assert(!fb.fStarts.find(1,mach_absolute_time()));
    assert(fb.waitSwap(0,5)==kIOReturnTimeout && houji_fb_wait_blocked==1 && houji_fb_wait_timeout==1);
    assert(submit(1)==kIOReturnTimeout && a.use==high+4 && a.retained==2);
    assert(submit(2,2)==0 && a.use==high+5 && b.use==1);
    assert(submit(3)==kIOReturnTimeout && a.use==high+5 && a.retained==3);
    assert(client(&r,false)==0 && client(&r,false)==0 && a.use==high+4);
    fb.pulse(); fb.copyFired(&fb,nullptr,1);
    assert(!wakes && a.retained==3 && a.use==high+4 && !fb.fFrames.complete(1));
    assert(fb.fCopyTrace.attempts==1 && fb.fCopyTrace.first>fb.fFrames.front()->queued);
    expectedAtWake=high+2;
    fb.allow=true;
    fb.pulse(); fb.copyFired(&fb,nullptr,1);
    assert(wakes==1 && a.retained==1 && a.use==high+2 && b.use==1);
    assert(!fb.fCopyTrace.attempts && !fb.fCopyTrace.first);
    assert(fb.waitSwap(1,5)==kIOReturnSuccess);
    left.use.drop(&a.use);
    assert(a.use==1 && client(&r,false)==0 && a.use==1);
    expectedAtWake=0;
    fb.pulse(); fb.copyFired(&fb,nullptr,1);
    assert(wakes==2 && !a.retained && !b.retained && !a.use && !b.use);
    assert(fb.fFrames.complete(2) && !locked);
    fb.copyFired(&fb,nullptr,1);
    assert(polls==4 && wakes==2 && !a.retained && !b.retained);
    token=0; physical=true;
    assert(!posts && !nx_idle_dispatches);
    fb.pulse();
    assert(submit(3)==0 && fb.fFrames.front()->queued);
    assert(posts==1 && nx_idle_dispatches==1);
    fb.allow=false; fb.copyFired(&fb,nullptr,1);
    fb.copyFired(&fb,nullptr,1);  // stale interrupt from the same tick
    assert(!fb.fMotion.frames && fb.fCopyTrace.attempts==1);
    fb.allow=true; fb.pulse(); fb.copyFired(&fb,nullptr,1);
    assert(fb.fMotion.frames==1 && fb.fMotion.retries==1 && fb.fMotion.producer>1);
    assert(fb.fMotion.copying==1 && fb.fMotion.conversion==1 && fb.fMotion.retirement==1);
    assert(submit(4)==0 && posts==1); // previous tick already consumed
    fb.pulse(); fb.copyFired(&fb,nullptr,1);
    assert(fb.fMotion.frames==2 && fb.fMotion.maxGap==fb.fMotion.last-fb.fMotion.first);
    physical=false; fb.pulse();
    assert(submit(5)==0 && !fb.fFrames.front()->queued && posts==1);
    fb.pulse(); fb.copyFired(&fb,nullptr,1);
    assert(!fb.fMotion.frames && !fb.fCopyTrace.attempts && !a.use && !a.retained);
    // A retry signal cannot grant a second dispatch for an unconverted
    // head, even when the original VSync opportunity is gone.
    token=88; fb.direct=true; fb.allow=false;
    fb.fStarts.begin(6,mach_absolute_time());
    assert(submit(6,0,3)==0 && fb.fFrames.front()->sourceId==1);
    fb.pulse();
    action=FlipAction::CheckAgain;
    const auto beforeTimer=mach_absolute_time();
    fb.copyFired(&fb,nullptr,1);
    assert(nx_rechecks==1 && armedAt==beforeTimer+1+fb.fVsyncPeriod/2);
    assert(a.retained && a.use && fb.fCopyTrace.attempts==1);
    const auto oldPosts=posts;
    fb.flipFired(&fb,&timer); // a superseded timer cannot signal
    assert(posts==oldPosts && !nx_recheck_signals);
    pendingCheck=true;
    fb.flipFired(&fb,&timer); fb.copyFired(&fb,nullptr,1);
    assert(posts==oldPosts+1 && nx_recheck_signals==1 && !nx_early_resumes);
    assert(fb.fCopyTrace.attempts==1 && a.retained && !fb.fFrames.complete(6));
    // Only a converted, tagged successor can resume after real proof.
    action=FlipAction::Resume; fb.allow=true; fb.copyFired(&fb,nullptr,1);
    assert(nx_early_resumes==1 && fb.fFrames.complete(6) && !a.use && !a.retained);
    assert(!fb.fCadence.available && !fb.fCopyTrace.attempts);
    timerResult=1; action=FlipAction::CheckAgain; fb.copyFired(&fb,nullptr,1);
    assert(nx_rechecks==1 && !fb.fCadence.available);
    nxFlipTimer=nullptr; action=FlipAction::CheckAgain; fb.copyFired(&fb,nullptr,1);
    assert(nx_rechecks==1 && !fb.fCadence.available);
    // A GPU event can continue only the retained head. It spends no
    // extra VSync and leaves the next swap held until a normal pulse.
    fb.allow=false; fb.pulse(); assert(submit(7)==0);
    fb.copyFired(&fb,nullptr,1);
    const auto waiting=fb.fFrames.front()->queued;
    assert(waiting && fb.fCopyTrace.attempts==1 && !fb.fCadence.available);
    assert(submit(8)==0 && a.use==2 && a.retained==2);
    fb.allow=true; retryQueued=waiting-1;
    fb.copyFired(&fb,nullptr,1);
    assert(a.use==2 && a.retained==2 && !fb.fFrames.complete(7));
    retryQueued=waiting; expectedAtWake=1;
    fb.copyFired(&fb,nullptr,1);
    assert(fb.fFrames.complete(7) && !fb.fFrames.complete(8) && a.use==1 && a.retained==1);
    retryQueued=waiting; fb.copyFired(&fb,nullptr,1);
    assert(!fb.fCopyTrace.attempts && !fb.fCadence.available && nx_early_resumes==1);
    assert(!fb.fFrames.complete(8) && a.use==1 && a.retained==1);
    expectedAtWake=0; fb.pulse(); fb.copyFired(&fb,nullptr,1);
    assert(fb.fFrames.complete(8) && !a.retained && !a.use);
    // A new VSync arrives on the other loop before this head retires.
    // Its queued signal can run on an empty FIFO before the next SwapEnd.
    const auto priorPosts=posts;
    assert(submit(9)==0);
    fb.pulse(); fb.tickDuringPresent=true;
    fb.copyFired(&fb,nullptr,1);
    assert(fb.fFrames.complete(9) && fb.fCadence.available && !a.use);
    fb.copyFired(&fb,nullptr,1);
    assert(submit(10)==0 && posts==priorPosts+1 && a.use==1);
    fb.copyFired(&fb,nullptr,1);
    assert(fb.fFrames.complete(10) && !fb.fCadence.available && !a.use);
    assert(submit(11)==0 && posts==priorPosts+1);
    fb.copyFired(&fb,nullptr,1); // delayed duplicate signal
    assert(!fb.fFrames.complete(11) && a.use==1);
    // A failed present keeps the original head. A queued successor
    // cannot use the incoming tick until the head has succeeded.
    fb.pulse(); fb.allow=false; fb.tickDuringPresent=true;
    fb.copyFired(&fb,nullptr,1);
    assert(!fb.fFrames.complete(11) && a.use==1 && fb.fCadence.available);
    assert(submit(12)==0 && posts==priorPosts+1 && a.use==2);
    fb.allow=true; expectedAtWake=1; fb.tickDuringPresent=true;
    fb.copyFired(&fb,nullptr,1);
    assert(fb.fFrames.complete(11) && !fb.fFrames.complete(12) && a.use==1);
    assert(fb.fCadence.available && !fb.fCadence.idle);
    expectedAtWake=0;
    fb.copyFired(&fb,nullptr,1);
    assert(fb.fFrames.complete(12) && !a.use && !fb.fCadence.available);
    nx769j_resident::CopyCadence schedule{};
    schedule.tick(100,false); schedule.drained();
    assert(schedule.enqueue(149,50) && !schedule.enqueue(149,50));
    assert(schedule.take() && !schedule.take());
    schedule.drained();
    assert(!schedule.enqueue(149,50)); // no replacement tick
    schedule.tick(200,false); schedule.drained();
    assert(!schedule.enqueue(250,50) && schedule.take()); // original expiry
    schedule.tick(300,false); schedule.drained();
    assert(!schedule.enqueue(299,50) && schedule.take()); // reversed
    schedule.tick(350,false); schedule.tick(400,false); schedule.drained();
    assert(schedule.enqueue(448,50) && schedule.take() && !schedule.take());
    assert(!schedule.enqueue(500, 50));
    schedule.tick(1000, true);
    assert(!schedule.enqueue(1050, 50)); // expired
    schedule.tick(2000, true);
    assert(!schedule.enqueue(1999, 50)); // reversed clock
    schedule.tick(3000, false);
    assert(!schedule.enqueue(3001, 50) && schedule.take() && !schedule.take());
    schedule.tick(4000, true);
    assert(schedule.enqueue(4049, 50) && !schedule.enqueue(4049, 50));
    schedule.tick(4050, false); // direct and timer signals coalesced
    assert(schedule.take() && !schedule.take());
    a.use=UINT64_MAX;
    assert(client(&l,true)==kIOReturnNoResources && client(&l,true,1)==kIOReturnNoResources);
    assert(a.use==UINT64_MAX && !left.use.held[0] && !left.use.held[1]);
    a.use=0;
    // Different user clients and display queues need no shared lock.
    auto busy=[](unsigned group) {
        nx769j_use::Client ref{};
        for (unsigned n=0;n<20000;++n) {
            nx769j_use::Frame<1> q{};
            assert(ref.update(&a.use,group,true) && q.take(0,&a.use));
            assert(ref.update(&a.use,group,false) && ref.update(&a.use,group,false));
            assert(uint32_t(__atomic_load_n(&a.use,__ATOMIC_ACQUIRE))>0);
            q.drop();
        }
    };
    std::thread t0(busy,0),t1(busy,1),t2(busy,0),t3(busy,1);
    t0.join(); t1.join(); t2.join(); t3.join();
    assert(!a.use);
}
"""


class SurfaceUse(unittest.TestCase):
    def test_balanced_users_and_display(self):
        fb = (DISPLAY / 'SweetFramebuffer.cpp').read_text()
        surface = (DISPLAY / 'SweetSurface.cpp').read_text()
        frame = fb[fb.index('struct HoujiDisplayFrame {'):fb.index('extern "C" void native_adreno_present_end')]
        enqueue = fb[fb.index('IOReturn\nAppleCLCD::swap('):fb.index('bool\nAppleCLCD::present(')]
        retire = fb[fb.index('#ifdef NX769J_RESIDENT_IO\nvoid\nAppleCLCD::flipFired('):
                    fb.index('void\nAppleCLCD::addClient(')]
        trap = surface[surface.index('static IOReturn houji_surface_use('):]
        trap = trap[:trap.index('#else')]
        self.assertIn('use.drop(surface->sharedUse());', surface)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'test.cpp'
            binary = source.with_suffix('.exe')
            source.write_text(STUBS + frame + trap + MOCK + enqueue + retire + CASES)
            compiler = os.getenv('CXX') or shutil.which('clang++') or shutil.which('g++')
            command = [compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2', '-pthread']
            if os.getenv('NX769J_TEST_SANITIZE'):
                command += ['-fsanitize=address,undefined', '-fno-sanitize-recover=all']
            subprocess.run(command + ['-I', str(DISPLAY), str(source), '-o', str(binary)], check=True)
            output = subprocess.check_output([str(binary)], timeout=15)
            self.assertIn(b'NX769J TL s id=77 swap=1 n=1 begin=', output)
            self.assertIn(b'observed=1 jobs=99 cp=12345678', output)
            self.assertIn(b'NX769J TL w id=77 swap=1', output)
            self.assertIn(b'blocked=1 ok=0', output)
            self.assertIn(b'blocked=0 ok=1', output)
            self.assertNotIn(b'NX769J TL s id=0 ', output)
            self.assertIn(b'NX769J TL b id=88 swap=6 begin=', output)
            self.assertRegex(output, rb'NX769J TL b id=88 swap=6 [^\r\n]+ cp=12345678 src=1\r?\n')
            self.assertNotIn(b'NX769J TL s id=88 ', output)
            self.assertNotIn(b'NX769J TL c id=88 ', output)


if __name__ == '__main__':
    unittest.main()
