"""R72 tests for paired scanout cadence, queue insertion and fence ownership."""
from pathlib import Path
import runpy
import unittest


WAKE = runpy.run_path(str(Path(__file__).with_name("test_nx769j_display_wake.py")))
LEGACY, OVERLAP = WAKE["LEGACY"], WAKE["OVERLAP"]
REFERENCE = WAKE["REFERENCE"]
between, compile_run = WAKE["between"], WAKE["compile_run"]

QUEUE_CASES = r"""
int main() {
    Display d;
    d.queued=nullptr;
    d.validate(&d.a,0);
    assert(!d.nxReview && !d.nxNudges);
    d.validate(&d.b,5); // blank
    assert(!d.nxReview && !d.nxNudges);
    d.validate(&d.b,0);
    assert(d.nxReview==2 && d.nxNudges==1 && d.latch.delay==80 && !d.offers);
    d.validate(&d.b,0); // a duplicate cannot keep postponing the check
    assert(d.nxNudges==1);
    d.nxReviewQueue();
    assert(d.nxReview==1 && !d.offers);
    d.queued=&d.b;
    d.nxReviewQueue();
    assert(d.nxRevisited==1 && !d.nxReview && d.offers==1);
    d.validate(&d.b,0);
    d.nxReviewQueue();
    assert(d.nxNudges==1 && d.offers==1 && !d.flips);
    d.finishGpuSwap(0);
    assert(!d.flips);
    d.retire();
    assert(d.flips==1 && !d.nxNext.request);

    Display withdrawn;
    withdrawn.validate(&withdrawn.b,0);
    withdrawn.b.generation=0;
    for(unsigned i=0;i<5;++i)withdrawn.nxReviewQueue();
    assert(!withdrawn.nxReview && !withdrawn.offers);
    // The regular kick may win the race before either timer.
    Display fast;
    fast.validate(&fast.b,0);
    fast.nxTryNext();
    fast.nxReviewQueue();
    assert(fast.offers==1 && !fast.nxRevisited && !fast.nxReview);
    // If the old head has retired, no deferred hint can promote a stale request.
    Display stale;
    stale.validate(&stale.b,0);
    stale.latchRequest=nullptr;
    stale.nxReviewQueue();
    assert(!stale.offers && !stale.nxReview);
}
"""

FENCE_CASES = r"""
int main() {
    arm=+[](uint32_t,uint32_t,uint32_t,bool){};
    Display d;
    d.directOn=d.gopFenceIrq=d.fenceWakeSource=d.gopSurfaceFence=true;
    OriginalLegacySwapRequest a,b,c;
    state=2; issued=50; done=49; clearSource=true;
    d.present(&a);
    assert(!queries && !d.reads && d.nxSingleWait==1);
    assert(d.timer.delay==150 && d.fenceTarget==50);
    issued=52;
    d.present(&a);
    assert(!queries && !d.reads && d.fenceTarget==50);
    done=50;
    d.present(&a);
    assert(d.reads==1 && !d.fenceFor);

    // A real completion during the page walk should require no timer.
    issued=55; done=51; progress=55; clearSource=false;
    d.present(&b);
    assert(queries==1 && d.nxWalkReady==1 && d.reads==2 && !d.fenceFor);
    // Observing some progress is insufficient if the target is still pending.
    issued=59; done=55; progress=58;
    d.present(&c);
    assert(queries==2 && d.nxWalkReady==1 && d.reads==2 && d.fenceTarget==59);
    state=1;
    d.present(&c);
    assert(d.timer.delay==175 && d.reads==2 && d.fenceTarget==59);
    ticks+=31000000;
    d.present(&c);
    assert(d.timer.delay==200 && d.reads==2);
    state=2; issued=60;done=59;
    d.present(&c);
    assert(d.reads==3);
}
"""


@unittest.skipUnless(REFERENCE.is_file(), "pinned GOP source unavailable")
class DisplayPace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = LEGACY["MODULE"].patch(REFERENCE.read_text(encoding="utf-8"))

    def test_queued_after_validation(self):
        text = self.text
        completion = between(text, "    void finishGpuSwap(int status) {", "            nxGpuDone=mach_absolute_time();")
        timer = between(text, "    void fenceTick(bool fromIrq=false) {", "        if(!fenceFor")
        review = between(text, "            if(reason==0 && primary", "            stat(0);")
        fixture = OVERLAP["HARNESS"].split("int main()")[0]
        fixture = fixture.replace('#include "completion.inc"', completion.split("\n", 1)[1] + "\n        }")
        fixture = fixture.replace('#include "timer.inc"', timer.split("\n", 1)[1])
        fixture = fixture.replace("    void retire() {", """
        bool nxSlowLatch=false;
        Timer latch,*latchTimer=&latch;
        void validate(Req request, unsigned reason) {
        """ + review + """
        }
        void retire() {""")
        compile_run(fixture + QUEUE_CASES)

    def test_full_frozen_prefix_and_post_lookup_completion(self):
        text = self.text
        fields = between(text, "    struct E1Snapshot {", "    const OriginalLegacySwapRequest *stagedRequest")
        fields += between(text, "    bool traceGpuComplete=false;", "    static void fenceFired(")
        info = between(text, "struct NativeAdrenoSurfaceFenceInfo {", 'extern "C" bool native_adreno_fences(')
        guard = between(text, "        if(!gpuWrote(request,", "        noteSurface(surface,memory);")
        fixture = LEGACY["FENCE_MODEL"].split("int main()")[0]
        fixture = fixture.replace("assert(us == 200);", "delay=us;").replace(
            "unsigned polls = 0;", "unsigned delay=0, polls=0;")
        fixture = fixture.replace("static uint32_t idleFence,issued;", "static uint32_t idleFence,issued,progress;")
        fixture = fixture.replace("*retired = done;", "*retired = progress && queries ? progress : done;")
        # The ticket function can change the hardware completion after the first poll.
        fixture = fixture.replace("static uint32_t state, done,", "static uint32_t state,")
        fixture = fixture.replace("idleFence,issued,progress;", "idleFence,issued,progress,done;")
        fixture = fixture.replace("*retired = progress && queries ? progress : done;", "*retired = done;")
        fixture = fixture.replace("++queries;", "++queries; if(progress)done=progress;")
        fixture = fixture.replace('#include "fence.inc"', fields).replace('#include "guard.inc"', guard)
        compile_run("#include <cstdint>\n" + info + fixture + FENCE_CASES)

    def test_preserves_hardware_proof(self):
        latch = between(self.text, "    void latchTick() {", "        if(!retireSwap(request,true,confirmedTime))")
        self.assertLess(latch.index("if(nxLatchPending(flush,late))"), latch.index("nxReviewQueue()"))
        self.assertLess(latch.index("nxReviewQueue()"), latch.index("armLatchTimer(false);"))
        self.assertIn("else if(unsigned delay=nxRetryUs(vsyncHz))", latch)
        self.assertIn("NX769J PACE n=", self.text)

    def test_measured_publication(self):
        code = between(self.text, "        if(primary && hz==60 && nx769j_measured_fixed_refresh()) {",
                       "        IOService::registerService(options);")
        compile_run(r"""
#include <cassert>
#include <cstdint>
#include <cstring>
static bool measured;
static bool nx769j_measured_fixed_refresh() {return measured;}
static void nanoseconds_to_absolutetime(uint64_t n,uint64_t *v){*v=n;}
static bool legacy;
static void native_legacy_set_refresh_properties(void *) {legacy=true;}
static void IOLog(const char *,...) {}
struct OSNumber {
    uint64_t number;
    static OSNumber *withNumber(uint64_t n,unsigned bits){assert(bits==64);return new OSNumber{n};}
    void release(){delete this;}
};
struct OSDictionary {
    unsigned count=0;
    static OSDictionary *withCapacity(unsigned n){assert(n==6);return new OSDictionary;}
    bool setObject(const char *k,OSNumber *n) {
        assert(n->number==(strstr(k,"MachTime")?16666666ull:(1ull<<32)/60));
        ++count;
        return true;
    }
    void release(){delete this;}
};
#define OSSafeReleaseNULL(p) do{if(p)p->release();p=nullptr;}while(0)
struct D {
    unsigned calls=0;
    bool setProperty(const char *k,OSDictionary *p) {
        assert(!strcmp(k,"IOMFBDisplayRefresh") && p->count==6);
        ++calls;
        return true;
    }
    void publish(unsigned hz,bool primary) {
""" + code + """
    }
};
int main(){
    D d;
    d.publish(60,true);
    measured=true;
    d.publish(60,false);
    d.publish(30,true);
    assert(!d.calls && !legacy);
    d.publish(60,true);
    assert(d.calls==1 && !legacy);
    d.publish(120,true);
    assert(d.calls==1 && legacy);
}
""")


if __name__ == "__main__":
    unittest.main()
