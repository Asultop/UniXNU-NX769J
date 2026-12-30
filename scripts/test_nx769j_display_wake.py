"""Host checks for the NX769J GPU-to-display software wake channel."""
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DISPLAY = ROOT / "package/display"
DRIVER = ROOT / "patches/drivers/Adreno740/nx769j-zzzzzzz-ios27-wake.patch"
LEGACY = runpy.run_path(str(ROOT / "scripts/test_nx769j_legacy_direct.py"))
OVERLAP = runpy.run_path(str(ROOT / "scripts/test_nx769j_overlap.py"))
REFERENCE = LEGACY["REFERENCE"]
CXX = shutil.which("clang++") or shutil.which("g++")

WAKE = r"""
#include <atomic>
#include <cassert>
#include <cstdint>
#include <mutex>
#include <thread>
using IOLock=std::mutex;
static bool failAllocation, contention;
static IOLock *IOLockAlloc() { static IOLock lock; return failAllocation ? nullptr : &lock; }
static void IOLockFree(IOLock *) { assert(false); }
static void IOLockLock(IOLock *l) { l->lock(); }
static void IOLockUnlock(IOLock *l) { l->unlock(); }
static bool IOLockTryLock(IOLock *l) { return !contention && l->try_lock(); }
extern "C" {
#include "Nx769jFenceWake.inc"
}
"""

RACES = r"""
static std::atomic<unsigned> notices;
static std::atomic<bool> enter,leave,detached;
static int owner,other;
static void signal(void *context) {
    assert(context==&owner);
    ++notices;
}
static void slow(void *context) {
    signal(context);
    enter=true;
    while (!leave) std::this_thread::yield();
    assert(!detached);
}
int main() {
    failAllocation=true;
    native_adreno_register_display_wake(signal,&owner);
    native_adreno_arm_display_watch(0,0,1,false);
    nx769j_display_progress(1);
    assert(!notices && !nx769j_display_consume(&owner));
    failAllocation=false;
    native_adreno_register_display_wake(signal,&owner);
    native_adreno_arm_display_watch(0,0,27,false);
    nx769j_display_progress(0);
    nx769j_display_progress(26);
    assert(!notices);
    contention=true;
    nx769j_display_progress(27);
    assert(!notices);
    contention=false;
    nx769j_display_progress(27);
    nx769j_display_progress(28);
    assert(notices==1 && !nx769j_display_consume(&other));
    assert(nx769j_display_consume(&owner)==2 && !nx769j_display_consume(&owner));
    // Late notify from a timer, stale notify across rearm, signed wrap.
    native_adreno_arm_display_watch(0,0,29,false);
    nx769j_display_progress(29);
    native_adreno_disarm_display_watch();
    assert(!nx769j_display_consume(&owner));
    native_adreno_arm_display_watch(0,0,0,false);
    nx769j_display_progress(0);
    assert(nx769j_display_consume(&owner)==1);
    native_adreno_arm_display_watch(0,0,31,false);
    nx769j_display_progress(31);
    native_adreno_arm_display_watch(0,0,UINT32_MAX,false);
    assert(!nx769j_display_consume(&owner));
    nx769j_display_progress(1);
    assert(nx769j_display_consume(&owner)==2);
    // A stopped display cannot invalidate another one's registration.
    native_adreno_register_display_wake(nullptr,&other);
    native_adreno_arm_display_watch(0,0,0,false);
    nx769j_display_progress(0);
    assert(nx769j_display_consume(&owner)==1);

    // Removing the source must wait for any in-flight callback.
    native_adreno_register_display_wake(slow,&owner);
    native_adreno_arm_display_watch(0,0,55,false);
    std::thread post([]{nx769j_display_progress(55);});
    while(!enter)std::this_thread::yield();
    std::thread stop([]{
        native_adreno_register_display_wake(nullptr,&owner);
        detached=true;
    });
    leave=true;
    post.join();stop.join();
    assert(detached && !nx769j_display_consume(&owner));
    unsigned before=notices;
    native_adreno_arm_display_watch(0,0,0,false);
    nx769j_display_progress(0);
    assert(notices==before);
}
"""

DISPLAY_CASES = r"""
#undef native_adreno_arm_display_watch
int main() {
    Display d;
    arm=native_adreno_arm_display_watch;
    native_adreno_register_display_wake([](void *p){++static_cast<Display *>(p)->posts;},&d);
    OriginalLegacySwapRequest a,b;
    d.gopFenceIrq=true;d.fenceWakeSource=true;
    state=1;d.present(&a);
    assert(d.reads==0 && d.timer.delay==200 && d.nxWakeArms==1);
    nx769j_display_progress(0);
    assert(d.posts==1 && !d.reads);
    state=2; issued=99;done=98;
    d.fenceWakeFired(&d,nullptr,1);
    assert(!d.reads && d.nxWakeLock==1 && d.fenceTarget==99 && d.timer.delay==400);
    // Completion on a different ring can send a hint. The global prefix
    // remains below the frozen fence, so the swap must wait.
    nx769j_display_progress(101);
    issued=102;
    d.fenceWakeFired(&d,nullptr,1);
    assert(!d.reads && d.nxWakeFence==1 && d.fenceTarget==99);
    nx769j_display_progress(99);
    done=99;
    d.fenceWakeFired(&d,nullptr,1);
    assert(d.reads==1 && !d.timer.delay && !d.fenceFor && d.nxWakeFence==2);
    d.present(&b);
    assert(d.timer.delay==400 && d.fenceTarget==102);
    nx769j_display_progress(102);
    done=102;
    d.fenceTick(false);
    assert(d.reads==2);
    // A late work-loop callback cannot steal the GPU reply deadline.
    d.gpuRequest=true;d.timer.delay=250000;
    d.fenceWakeFired(&d,nullptr,1);
    assert(d.reads==2 && d.timer.delay==250000 && d.nxWakeStale==1);
    native_adreno_register_display_wake(nullptr,&d);
}
"""


def compile_run(source):
    if not CXX:
        raise unittest.SkipTest("C++17 compiler required")
    with tempfile.TemporaryDirectory() as tmp:
        src, exe = Path(tmp) / "wake.cpp", Path(tmp) / "wake.exe"
        src.write_text(source, encoding="utf-8")
        subprocess.run([CXX, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-I", str(DISPLAY), str(src), "-o", str(exe)], check=True, timeout=60)
        subprocess.run([str(exe)], check=True, timeout=15)


def between(text, start, end):
    pos = text.index(start)
    return text[pos:text.index(end, pos)]


class WakeTests(unittest.TestCase):
    def test_mainline_retired_prefix_and_board_unlock(self):
        compile_run("#define NX769J_GOP_MAINLINE 1\n" + WAKE + r"""
static void (*cb)(void *);
static void *cookie;
static unsigned owner, posted;
static bool immediate;
extern "C" void native_adreno_register_display_wake(void (*f)(void *), void *ctx) {
    assert(!nxWakeLock || nxWakeLock->try_lock());
    if(nxWakeLock) nxWakeLock->unlock();
    cb=f;cookie=ctx;
}
extern "C" void native_adreno_arm_display_watch(uint32_t a, uint32_t b, uint32_t t, bool surface) {
    assert(!a && !b && t && !surface);
    if(immediate && cb) cb(cookie);
}
extern "C" void native_adreno_disarm_display_watch() {}
static void signal(void *ctx) {assert(ctx==&owner); ++posted;}
int main() {
    nxRegisterDisplayWake(signal,&owner);
    assert(cb && cookie==nxWakeLock);
    immediate=true;
    nxArmDisplayWatch(44);
    assert(posted==1);
    nx769j_display_progress(44);
    assert(posted==1 && nx769j_display_consume(&owner)==2);
    nxArmDisplayWatch(0);
    cb(cookie);
    assert(posted==1);
    nx769j_display_progress(0);
    assert(posted==2 && nx769j_display_consume(&owner)==1);
    immediate=false;
    nxArmDisplayWatch(57);
    nx769j_display_progress(56);
    contention=true;
    cb(cookie);
    contention=false;
    assert(posted==2);
    nx769j_display_progress(57);
    cb(cookie);
    assert(posted==3 && nx769j_display_consume(&owner)==2);
    nxArmDisplayWatch(59);
    nxDisarmDisplayWatch();
    cb(cookie);
    assert(posted==3);
    nxRegisterDisplayWake(nullptr,&posted);
    assert(cb);
    nxRegisterDisplayWake(nullptr,&owner);
    assert(!cb && !cookie);
}
""")

    def test_one_shot_and_unregister(self):
        compile_run(WAKE + RACES)

    def test_driver_unlock_precedes_signal(self):
        patch = DRIVER.read_text(encoding="utf-8")
        self.assertLess(patch.index("IOLockUnlock(g.lock);"), patch.index("nx769j_display_progress(0);"))
        self.assertIn("status==kIOReturnSuccess && poll.fence && poll.fence<=UINT32_MAX", patch)
        self.assertNotIn("RBBM_INT_0_MASK", patch)

    @unittest.skipUnless(REFERENCE.is_file(), "pinned GOP source unavailable")
    def test_live_fence_proof_and_stale_wake(self):
        text = LEGACY["MODULE"].patch(REFERENCE.read_text(encoding="utf-8"))
        fields = between(text, "    struct E1Snapshot {", "    const OriginalLegacySwapRequest *stagedRequest")
        fields += between(text, "    bool traceGpuComplete=false;", "    static void fenceFired(")
        info = between(text, "struct NativeAdrenoSurfaceFenceInfo {", 'extern "C" bool native_adreno_fences(')
        guard = between(text, "        if(!gpuWrote(request,", "        noteSurface(surface,memory);")
        wake = between(text, "    static void fenceWakeFired(", "    bool presentNotDue(")
        wake = wake.replace("NativeLegacyDisplay", "Display")
        tick = between(text, "        if(fromIrq) {", "        if(nxNext.request) {nxAdvance();return;}")
        driver = LEGACY["FENCE_MODEL"].split("int main()")[0]
        driver = driver.replace("assert(us == 200);", "delay=us;")
        driver = driver.replace("void cancelTimeout() {}", "unsigned delay=0; void cancelTimeout() {delay=0;}")
        driver = driver.replace("struct Display {", "struct IOInterruptEventSource {}; using OSObject=void; struct Display {")
        driver = driver.replace("void disarmFenceWatch() {}", """
        void disarmFenceWatch() {fenceWatchArmed=false;native_adreno_disarm_display_watch();}
        unsigned posts=0;
        bool gpuRequest=false,nxOffered=false;
        void fenceTick(bool fromIrq) {
        """ + tick + """
            present(fenceFor);
        }
        """ + wake)
        driver = driver.replace('#include "fence.inc"', fields).replace('#include "guard.inc"', guard)
        driver = driver.replace("if(&native_adreno_disarm_display_watch)", "")
        compile_run(WAKE + info + driver + DISPLAY_CASES)

    @unittest.skipUnless(REFERENCE.is_file(), "pinned GOP source unavailable")
    def test_revocation_and_overlap(self):
        text = LEGACY["MODULE"].patch(REFERENCE.read_text(encoding="utf-8"))
        stop = between(text, "    void stop(IOService *provider) override", "    void kickOnce()")
        self.assertLess(stop.index("auto revoke="), stop.index("d->gpuRequest=nullptr"))
        self.assertLess(stop.index("d->disarmFenceWatch()"), stop.index("d->gpuRequest=nullptr"))
        self.assertLess(stop.index("native_adreno_register_display_wake(nullptr,this)"),
                        stop.index("fenceWakeSource->disable()"))
        self.assertIn("nxValidated!=validatedMachAt(request)", text)
        completion = between(text, "    void finishGpuSwap(int status) {", "            nxGpuDone=mach_absolute_time();")
        timer = between(text, "    void fenceTick(bool fromIrq=false) {", "        if(!fenceFor")
        fixture = OVERLAP["HARNESS"].split("int main()")[0]
        fixture = fixture.replace('#include "completion.inc"', completion.split("\n", 1)[1] + "\n        }")
        fixture = fixture.replace('#include "timer.inc"', timer.split("\n", 1)[1])
        compile_run(fixture + """
        int main() {
            Display d;
            d.nxTryNext();
            ++d.b.generation;
            d.finishGpuSwap(0);
            assert(d.nxAborted==1 && !d.nxNext.request && !d.flips && !d.timer.delay);
            d.retire();
            assert(!d.flips && d.kicks==1);
        }
        """)


if __name__ == "__main__":
    unittest.main()
