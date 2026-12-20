"""Run the production queued-conversion state machine with simulated work-loop callbacks."""
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "out/ufs-r20/r22/NativeLegacyDisplay.cpp"
HARNESS = r"""
#include <cassert>
#include <cstdint>
#include <cstring>
struct OSObject {bool metaCast(const char *)const{return true;}};
struct IOMemoryDescriptor:OSObject {uint64_t getLength(){return 8960u*2480u;}};
struct OriginalLegacySwapRequest {OSObject *surface;uint64_t generation;};
struct E1Snapshot {};
struct Pin {bool deferred=false;bool hasDeferredRetire()const{return deferred;}};
struct Timer {
    unsigned delay=0;
    void setTimeoutUS(unsigned t){delay=t;}
    void cancelTimeout(){delay=0;}
};
constexpr int kIOReturnTimeout=1,kBootStride=4464,kRequestSurfaces=0;
struct Display {
    IOMemoryDescriptor src{},target{};
    OriginalLegacySwapRequest a{&src,10}, b{&src,20};
    using Req=const OriginalLegacySwapRequest *;
    Req head=&a,queued=&b,latchRequest=&a,stagedRequest=nullptr,gpuRequest=nullptr,fenceFor=nullptr;
    bool logicalPM=true,primary=true,directOn=true,gopDirectPipeline=true,nxSplash=true;
    bool gpuBypass=false,gpuRetired=false,nxDraining=false,transferred=true;
    bool fenceCaptured=false,fenceReady=true,worker=true,accept=true,due=true,success=true;
    unsigned offers=0,flips=0,kicks=0;
    int nxDelivered=-1;
    void nxFinishLease(int) {}
    bool nxShowResult(Req r){return nxPresentPixels(r,&target,kBootStride,1116,2480,false);}
    bool nxOfferFrame(IOMemoryDescriptor *m,uint64_t stride) {
        return native_legacy_gpu_offer(this,m,stride,1116,2480,halfOfferFormat());
    }
    uint64_t fenceSince=0,nxOffered=0,nxEntry=0,nxGpuDone=0,nxFenceDone=0,clock=100;
    struct {uint64_t begin=1;} nxRate;
    Req nxHead=&a;
    Timer timer,*fenceTimer=&timer;
    Pin snapshotPin;
    E1Snapshot pendingE1;
    Req pendingSwapRequest()const{return head;}
    Req queuedAfter(Req req)const{return req==&a?queued:nullptr;}
    bool isValidated(Req r)const{return r->generation!=0;}
    uint64_t validatedMachAt(Req r)const{return r->generation;}
    bool nxReady()const{return true;}
    bool seqOf(Req)const{return false;}
    bool presentNotDue(Req)const{return !due;}
    void disarmFenceWatch(){}
    void kickSwapQueue(){++kicks;}
    void nx769j_gc_disable(){worker=false;}
    IOMemoryDescriptor *nx769j_gc_target(){return worker?&target:nullptr;}
    static bool nativeHalf(unsigned,unsigned){return true;}
    static unsigned native_legacy_surface_format(OSObject *){return 0;}
    static unsigned native_legacy_surface_planes(OSObject *){return 0;}
    IOMemoryDescriptor *native_legacy_surface_descriptor(OSObject *){return &src;}
    static unsigned native_legacy_surface_stride(OSObject *){return 8960;}
    static unsigned native_legacy_surface_width(OSObject *){return 1116;}
    static unsigned native_legacy_surface_height(OSObject *){return 2480;}
    static unsigned native_legacy_surface_allocation(OSObject *){return 8960*2480;}
    static bool native_legacy_surface_bounds(...){return true;}
    bool gpuWrote(Req r,void *,E1Snapshot *,IOMemoryDescriptor *) {
        fenceFor=fenceReady?nullptr:r;
        if(!fenceReady)timer.setTimeoutUS(200);
        return fenceReady;
    }
    void noteSurface(OSObject *,IOMemoryDescriptor *){}
    unsigned halfOfferFormat(){return 3;}
    bool native_legacy_gpu_offer(Display *,IOMemoryDescriptor *,uint64_t,unsigned,unsigned,unsigned) {
        assert(!gpuRequest && !nxDraining && !nxNext.done);++offers;return accept;
    }
    void nxEnter(Req r){nxHead=r;}
    bool nxPresentPixels(Req r,IOMemoryDescriptor *m,unsigned,unsigned,unsigned,bool) {
        assert(head==r && !latchRequest && !snapshotPin.deferred && m==&target);
        assert(nxHead==r && nxEntry<=nxFenceDone && nxFenceDone<=nxGpuDone);
        if(success)++flips;
        return success;
    }
    uint64_t mach_absolute_time(){return ++clock;}
    void IOLog(const char *,...) {}
    void absolutetime_to_nanoseconds(uint64_t ticks,uint64_t *ns){*ns=ticks*1000;}
    #include "Nx769jOverlap.inc"
    void finishGpuSwap(int status) {
        #include "completion.inc"
        assert(false);
    }
    void onTimer() {
        #include "timer.inc"
        if(nxNext.request)nxAdvance();
    }
    void retire() {
        latchRequest=nullptr;
        head=queued;
        snapshotPin.deferred=false;
        if(!nxResume()){transferred=false;kickSwapQueue();}
    }
};
int main() {
    {Display d;d.nxTryNext();d.nxTryNext();assert(d.offers==1 && d.timer.delay==250000);
     d.finishGpuSwap(0);d.nxTryNext();assert(d.offers==1 && !d.flips && !d.kicks && d.nxEarly==1);
     d.retire();assert(d.flips==1 && !d.nxNext.request && !d.kicks);}
    {Display d;d.nxTryNext();d.retire();assert(d.transferred && !d.kicks && d.gpuRequest);
     d.finishGpuSwap(0);assert(d.nxLate==1 && d.flips==1);}
    {Display d;d.nxTryNext();d.latchRequest=nullptr;d.snapshotPin.deferred=true;
     d.finishGpuSwap(0);assert(!d.flips);d.retire();assert(d.flips==1);}
    {Display d;d.fenceReady=false;d.nxTryNext();assert(!d.offers && d.timer.delay==200);
     d.retire();assert(!d.kicks && !d.offers);d.fenceReady=true;d.onTimer();
     assert(d.offers==1);d.finishGpuSwap(0);assert(d.flips==1);}
    {Display d;d.nxTryNext();d.clock+=250001;d.onTimer();
     assert(d.nxDraining && !d.kicks && !d.flips && d.nxAborted==1);
     d.nxTryNext();assert(d.offers==1);d.retire();d.finishGpuSwap(0);
     assert(!d.nxDraining && !d.flips && d.kicks==1);}
    {Display d;d.nxTryNext();d.finishGpuSwap(0);++d.b.generation;d.retire();
     assert(!d.flips && d.kicks==1);}
    {Display d;d.nxTryNext();d.finishGpuSwap(5);assert(!d.worker && !d.kicks);
     d.retire();assert(!d.flips && d.kicks==1);}
    {Display d;d.nxTryNext();d.finishGpuSwap(0);d.nxCancelNext();d.retire();
     assert(!d.flips && d.kicks==1);}
    {Display d;d.due=false;d.nxTryNext();assert(!d.offers);
     d.due=true;d.b.surface=nullptr;d.nxTryNext();assert(!d.offers && !d.kicks);}
    {Display d;d.accept=false;d.nxTryNext();assert(!d.kicks && !d.nxNext.request);
     d.retire();assert(!d.flips && d.kicks==1);}
}
"""


class OverlapTests(unittest.TestCase):
    def test_both_completion_orders_and_failed_handoffs(self):
        if not REFERENCE.exists():
            self.skipTest("needs pinned GopFramebuffer source")
        patch = runpy.run_path(str(ROOT / "scripts/nx769j_legacy_direct.py"))["patch"]
        text = patch(REFERENCE.read_text(encoding="utf-8"))
        start = text.index("    void finishGpuSwap(int status) {")
        completion = text[text.index("\n", start):text.index("            nxGpuDone=mach_absolute_time();", start)]
        start = text.index("    void fenceTick(bool fromIrq=false) {")
        timer = text[text.index("\n", start):text.index("        if(!fenceFor", start)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "completion.inc").write_text(completion + "\n        }\n")
            (root / "timer.inc").write_text(timer)
            (root / "test.cpp").write_text(HARNESS)
            compiler = shutil.which("clang++") or shutil.which("g++")
            subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-I", str(ROOT / "package/display"), "test.cpp", "-o", "test.exe"],
                           check=True, cwd=root)
            subprocess.run([str(root / "test.exe")], check=True, cwd=root, timeout=5)


if __name__ == "__main__":
    unittest.main()
