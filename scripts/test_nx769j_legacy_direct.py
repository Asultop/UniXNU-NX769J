"""Host regression for the NX769J GopFramebuffer direct-scanout adaptation."""
from pathlib import Path
import hashlib
import importlib.util
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("nx769j_legacy_direct", ROOT / "scripts/nx769j_legacy_direct.py")
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)
REFERENCE = ROOT / "out/ufs-r20/r22/NativeLegacyDisplay.cpp"

FENCE_MODEL = r"""
static unsigned nx769j_hot_profile() { return 0; }
#include <cassert>
#include <cstdint>
struct OriginalLegacySwapRequest {};
struct IOMemoryDescriptor {};
static bool clearSource;
static uint32_t idleFence,issued;
static unsigned queries;
static bool nx769j_display_idle(uint32_t *f) { *f=idleFence; return idleFence!=0; }
static uint32_t writer;
static bool nx769j_surface_ticket(IOMemoryDescriptor *s,uint64_t *pages,uint32_t target,uint32_t *out) {
    assert(s && pages && target==issued);
    ++queries;
    *out=writer;
    return clearSource;
}
static void IOLog(const char *,...) {}
struct DirectSlot { uint64_t physical, midPhysical, lastPhysical; };
struct Timer {
    unsigned polls = 0;
    void setTimeoutUS(unsigned us) { assert(us == 200); ++polls; }
    void cancelTimeout() {}
};
static uint32_t state, done, native_legacy_direct[14];
static uint64_t ticks = 1, native_legacy_last_display_wait, native_legacy_e1_stats[16];
static uint64_t mach_absolute_time() { return ticks; }
static void absolutetime_to_nanoseconds(uint64_t delta, uint64_t *ns) { *ns = delta; }
static auto provider = +[](uint32_t *submitted, uint32_t *retired, uint32_t *detail) {
    detail[2] = state;
    if (state != 2) return false;
    *submitted = issued;
    *retired = done;
    return true;
};
#define native_adreno_fences_detail (*provider)
static bool (*legacy)(uint32_t *, uint32_t *);
#define native_adreno_fences (*legacy)
static bool (*surface)(uint64_t, uint64_t, uint64_t, NativeAdrenoSurfaceFenceInfo *);
#define native_adreno_surface_fence (*surface)
static void (*arm)(uint32_t, uint32_t, uint32_t, bool);
#define native_adreno_arm_display_watch (*arm)
enum { GpuTraceDisplayFence, kIOReturnNotReady };
struct Display {
    bool nxSplash=true;
    unsigned vsyncHz=120;
    uint64_t storage=0,*directPages=&storage;
    IOMemoryDescriptor descriptor,*memory=&descriptor;
    Timer timer, *fenceTimer = &timer;
    bool directOn = false, fenceWakeSource = false, transferred = false;
    uint32_t lastFenceWaitUs = 0, reads = 0, refused = 0;
    uint64_t nxFenceDone = 0;
    void disarmFenceWatch() {}
    uint64_t nowUs() { return ticks / 1000; }
    int traceId(const OriginalLegacySwapRequest *) { return 0; }
    void gpuTraceEvent(...) {}
    void stat(unsigned) {}
    void note(...) {}
    void native_legacy_transfer_observed(...) { ++refused; }
#include "fence.inc"
    void present(const OriginalLegacySwapRequest *request) {
        transferred = false;
#include "guard.inc"
        ++reads;
    }
};
int main() {
    Display d{};
    OriginalLegacySwapRequest a, b;
    d.present(&a); // No GPU published.
    assert(d.reads == 1 && !d.fenceFor && !d.timer.polls);
    state = 1; d.present(&a); // Busy lock.
    assert(d.reads == 1 && d.transferred && !d.fenceCaptured);
    state = 2; issued = 42; done = 41; d.present(&a);
    assert(d.reads == 1 && d.fenceTarget == 42 && d.timer.polls == 2);
    state = 0; d.present(&a); // Lost status cannot clear an existing wait.
    assert(d.reads == 1 && d.fenceCaptured);
    state = 3; ticks += 250000000; d.present(&a);
    assert(d.reads == 1 && !d.transferred && d.refused == 1 && d.timer.polls == 3);
    state = 2; issued = 48; done = 42; d.present(&a);
    assert(d.reads == 2 && !d.fenceFor); // Target stays at the original 42.
    d.fenceTimer = nullptr;
    d.present(&b);
    assert(d.reads == 2 && d.refused == 2 && !d.transferred);
    done = issued; d.present(&b);
    assert(d.reads == 3);
    Display accelerated{};
    accelerated.gopSurfaceFence=true;
    state=2; issued=49; done=48; clearSource=true;
    accelerated.present(&a);
    assert(queries==1 && accelerated.reads==1 && !accelerated.timer.polls);
    clearSource=false;
    accelerated.present(&b);
    assert(queries==2 && accelerated.reads==1 && accelerated.timer.polls==1);
    issued=51; clearSource=true;
    accelerated.present(&b);
    assert(queries==2 && accelerated.reads==1 && accelerated.fenceTarget==49);
    state=1; idleFence=48; accelerated.present(&b);
    assert(accelerated.reads==1);
    idleFence=51; accelerated.present(&b);
    assert(accelerated.reads==2);
    state=3; accelerated.present(&a);
    assert(accelerated.reads==2);
    state=2; issued=0xfffffffe; done=0xfffffffd; clearSource=false;
    accelerated.present(&a);
    assert(accelerated.reads==2);
    issued=2; done=1; accelerated.present(&a);
    assert(accelerated.reads==3);
    issued=12; done=5; clearSource=true; writer=8;
    accelerated.present(&b);
    assert(accelerated.reads==3 && accelerated.fenceTarget==8);
    issued=20; done=8;
    accelerated.present(&b);
    assert(accelerated.reads==4 && accelerated.nxNarrowed==1);
}
"""


class LegacyDirectTests(unittest.TestCase):
    def test_active_writers_match_the_frozen_target(self):
        compiler = shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            self.skipTest("C++ compiler required")
        patch = ROOT / "patches/drivers/Adreno740/nx769j-zzz-ios27-display-fence.patch"
        source = "\n".join(line[1:] for line in patch.read_text().splitlines()
                           if line.startswith((" ", "+")))
        def method(cls):
            start = source.index("bool " + cls + "::excludesSurface(")
            return source[start:source.index("\n}", start)+2]
        program = r"""
#include "Nx769jDisplayFence.h"
#include "Nx769jGpuAccess.h"
#include <cassert>
using namespace nx769j_access;
using namespace nx769j_fence;
struct Span {uint64_t offset,physical,bytes;};
struct Buffer {
    Span span{0,4096,4*4096};
    bool imported()const{return true;}
    const Span *spans()const{return &span;}
    unsigned spanCount()const{return 1;}
    uint64_t bytes()const{return span.bytes;}
};
struct NativeAdrenoVm {
    bool attached_=true,poisoned_=false;
    struct Mapping {Buffer *memory;};
    Buffer data{};
    Mapping m{&data};
    const Mapping *find(uint64_t h)const{return h==7?&m:nullptr;}
    bool excludesSurface(const Plan &,const Surface &,unsigned &) const;
};
struct NativeAdrenoSubmit {
    bool attached_=true,poisoned_=false;
    Idle display_idle_{};
    struct Job {bool active;uint32_t fence,replays; NativeAdrenoVm *vm; Plan plan;};
    Job jobs_[2]{};
    bool excludesSurface(const Surface &,uint32_t);
};
""" + method("NativeAdrenoVm") + "\n" + method("NativeAdrenoSubmit") + r"""
int main() {
    NativeAdrenoVm vm;
    NativeAdrenoSubmit submit;
    uint64_t pages[Surface::Slots]{};
    Surface s{pages};
    assert(s.add(8192));
    auto &j=submit.jobs_[0];
    j.active=true;j.fence=99;j.vm=&vm;
    assert(!submit.excludesSurface(s,100));
    j.plan.complete=true;j.plan.count=1;
    j.plan.entries[0]={7,1,Read|1};
    assert(submit.excludesSurface(s,100));
    j.plan.entries[0].access=Write|1;
    assert(!submit.excludesSurface(s,100));
    j.plan.entries[0].offset=2;
    assert(submit.excludesSurface(s,100));
    auto &later=submit.jobs_[1];
    later=j;later.plan.entries[0].offset=1;later.fence=101;
    assert(submit.excludesSurface(s,100) && !submit.excludesSurface(s,101));
    later.fence=0xfffffffe;
    assert(!submit.excludesSurface(s,2));
    later.active=false;j.replays=1;
    assert(!submit.excludesSurface(s,100));
    j.replays=0;j.plan.entries[0].handle=8;
    assert(!submit.excludesSurface(s,100));
    j.active=false;submit.display_idle_.disable();
    assert(!submit.excludesSurface(s,100));
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "writers.cpp").write_text(program)
            subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-I", str(ROOT / "package/gpu"), "writers.cpp", "-o", "writers.exe"],
                           cwd=root, check=True)
            subprocess.run([str(root / "writers.exe")], cwd=root, check=True, timeout=10)

    def test_display_fence_page_aliases_and_retirement(self):
        compiler = shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            self.skipTest("C++ compiler required")
        code = r"""
#include "Nx769jDisplayFence.h"
#include <cassert>
using namespace nx769j_fence;
struct Span {uint64_t offset,physical,bytes;};
int main() {
    constexpr uint64_t P=4096;
    uint64_t pages[Surface::Slots]={};
    Surface s{pages};
    assert(!s.add(0) && !s.add(5));
    for(unsigned i=0;i<5425;++i)assert(s.add((i*7+1)*P));
    for(unsigned i=0;i<5425;++i)assert(!s.excludes((i*7+1)*P));
    unsigned budget=16384;
    // Only an interior page overlaps, and a read starts in the middle of a span.
    Span alias[]={{0,40000*P,3*P},{3*P,6*P,4*P},{7*P,50000*P,5*P}};
    assert(!s.disjoint(alias,3,0,12*P,budget));
    assert(s.disjoint(alias,3,P,4*P,budget));
    assert(!s.disjoint(alias,3,5*P,P,budget));
    assert(s.disjoint(alias,3,6*P,5*P,budget));
    assert(!s.disjoint(alias,3,11*P,2*P,budget));
    assert(!s.disjoint(alias,3,UINT64_MAX-P+1,P,budget));
    assert(!s.disjoint(alias,3,1,P,budget));
    budget=1;
    assert(!s.disjoint(alias,3,0,2*P,budget));
    for(auto &p:pages)p=P;
    assert(!s.add(2*P) && !s.excludes(2*P));
    Idle idle{};
    assert(!idle.load());
    idle.publish(100);
    assert(idle.load()==100);
    {
        Idle::Dispatch submit(idle);
        assert(!idle.load());
        idle.publish(101);
        assert(!idle.load());
    }
    assert(!idle.load());
    idle.publish(102);
    assert(idle.load()==102);
    idle.disable();
    idle.publish(103);
    assert(!idle.load());
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'fence.cpp').write_text(code)
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            '-I', str(ROOT / 'package/gpu'), 'fence.cpp', '-o', 'fence.exe'],
                           cwd=root, check=True)
            subprocess.run([str(root / 'fence.exe')], cwd=root, check=True, timeout=10)

    def test_pinned_reference_is_patched_once(self):
        if not REFERENCE.is_file():
            self.skipTest("pinned NativeLegacyDisplay source is not present")
        raw = REFERENCE.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         "59b4473102808d2ccf8e946d35e813e251f94c0de42fba6de97859c4b9641643")
        patched = MODULE.patch(raw.decode("utf-8"))
        self.assertIn("kVig[2]={0x5000,0x7000},kCtlFlush=0x16018", patched)
        self.assertIn("kBootIova=0xe3940000U,kBootStride=0x1170", patched)
        self.assertIn("mdp[kCtlFlush/4]=nxPipeMask;", patched)
        self.assertIn("kDirectSlots=3;", patched)
        self.assertIn("if(!nxMatches(kBootIova))return;", patched)
        self.assertEqual(patched.count("nxArmLatch();"), 1)
        self.assertLess(patched.index("mdp[kCtlFlush/4]=nxPipeMask;"), patched.index("nxArmLatch();"))
        self.assertIn("nxRetryUs(vsyncHz)", patched)
        self.assertIn("if(directOn && nxPresentBlank(request,bw,bh))return;", patched)
        self.assertNotIn("for(uint32_t vig:kVig){mdp[(vig+0x14)/4]=iova", patched)
        self.assertEqual(patched.count("void flip(uint32_t iova,uint32_t stride)"), 1)
        self.assertEqual(patched.count('unsigned mode=2;PE_parse_boot_argn("fb-half"'), 2)
        self.assertNotIn('unsigned mode=1;PE_parse_boot_argn("fb-half"', patched)
        self.assertIn("unsigned mode=nx769j_scanout_mode();", patched)
        self.assertNotIn('PE_parse_boot_argn("dpu-scanout"', patched)
        self.assertIn("extern \"C\" unsigned nx769j_scanout_mode(void);", patched)
        self.assertIn("nx769j_display_dpu_map", patched)
        self.assertIn("nx769j_display_dpu_state", patched)
        self.assertNotIn("native_ufs_dpu_map", patched)
        self.assertNotIn("native_ufs_dpu_state", patched)
        self.assertIn("withRange(0xae00000,0x84000)", patched)
        self.assertNotIn("withRange(0xae01000", patched)
        self.assertIn("pending=(flush&nxPipeMask)!=0", patched)
        self.assertIn("if(!nxReleaseSlot(unsigned(pick)))return -1;", patched)
        self.assertIn("if(!nxIdle(k))continue;", patched)
        self.assertIn("if(!gpuWrote(request,nullptr,&pendingE1,memory))", patched)
        self.assertIn("nx769j_surface_ticket(source,directPages,fenceTarget,&writer)", patched)
        self.assertIn("if(nxPresentHalf(request,memory,sourceStride,width,height))return;", patched)
        self.assertIn("const bool useE1Query=false;", patched)
        self.assertNotIn('PE_parse_boot_argn("vsync",', patched)
        self.assertIn("!&nx769j_display_dpu_map", patched)
        self.assertNotIn("nx769j_compositor_submits", patched)
        self.assertLess(patched.index("loop->addEventSource(fenceTimer)"), patched.index("if(mode<2"))
        self.assertEqual(patched.count("loop->addEventSource(fenceTimer)"), 1)
        self.assertEqual(patched.count("gpuWrote(request,"), 1)
        head = patched[patched.index("    void kickOnce()"):]
        self.assertLess(head.index("gpuWrote(request,"), head.index("descriptor->readBytes("))
        scanout = (ROOT / 'package/display/Nx769jScanout.inc').read_text(encoding='utf-8')
        probe = (ROOT / 'package/display/LegacyDisplayProbe.cpp').read_text(encoding='utf-8')
        builder = (ROOT / 'scripts/build-gop-legacy-display-27.py').read_text(encoding='utf-8')
        self.assertIn('bool nxCaptureRGB(uint8_t *out)', scanout)
        self.assertIn('nx769j_shot_arm(this)', scanout)
        self.assertIn('nx769j_shot_request(void)', probe)
        self.assertIn('nx769j_scanout_capture(panel, captureRGB)', probe)
        self.assertIn('nx769j_scanout_capture(void *panel, uint8_t *out)', builder)

    def test_gop_fence_wait(self):
        compiler = shutil.which("clang++") or shutil.which("g++")
        if not compiler or not REFERENCE.is_file():
            self.skipTest("C++ compiler and pinned GopFramebuffer source required")
        text = MODULE.patch(REFERENCE.read_text(encoding="utf-8"))

        def part(start, end):
            at = text.index(start)
            return text[at:text.index(end, at)]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fence = part("    struct E1Snapshot {", "    const OriginalLegacySwapRequest *stagedRequest")
            fence += part("    bool traceGpuComplete=false;", "    static void fenceFired(")
            (root / "fence.inc").write_text(fence, encoding="utf-8")
            guard = part("        if(!gpuWrote(request,", "        noteSurface(surface,memory);")
            (root / "guard.inc").write_text(guard, encoding="utf-8")
            source = root / "main.cpp"
            info = part("struct NativeAdrenoSurfaceFenceInfo {", 'extern "C" bool native_adreno_fences(')
            source.write_text("#include <cstdint>\n" + info + FENCE_MODEL, encoding="utf-8")
            exe = root / "fence.exe"
            subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            str(source), "-o", str(exe)], check=True, timeout=120)
            subprocess.run([str(exe)], check=True, timeout=15)

    def test_live_slot_is_never_recycled(self):
        compiler = shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            self.skipTest("C++ compiler required")
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'scanout.exe'
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            str(ROOT / 'package/tests/Nx769jScanout.cpp'), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=15)

    def test_anchor_drift_fails_closed(self):
        with self.assertRaises(ValueError):
            MODULE.patch(MODULE.OLD_CONSTANTS.replace("0x15018", "0x15019") + "\n" +
                         MODULE.OLD_FLIP + "\n" + MODULE.OLD_START)


if __name__ == "__main__":
    unittest.main()
