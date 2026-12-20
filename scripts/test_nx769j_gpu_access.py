"""Compile the NX769J VM maintenance method with a synthetic mapping table."""
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r"""
#include "Nx769jGpuAccess.h"
#include "Nx769jGpuCoherence.h"
static unsigned native_adreno_coherent_skips[4]{};
#include <cassert>
using namespace nx769j_access;
using IOReturn = int;
enum { kIOReturnSuccess=0, kIOReturnNotReady=1, ArmSmmu4KStateMismatch=2, kIOReturnBadArgument=4,
       ArmSmmu4KIoError=3, ArmSmmu4KWrite=2, NativeAdrenoPhaseComplete=5, NativeAdrenoPhaseSubmit=3 };
struct Buffer {
    bool imp,sys=true,wc=false;
    unsigned sends=0,gets=0;
    size_t off=0,len=0;
    bool write=false;
    bool imported()const{return imp;}
    bool system()const{return sys;}
    bool writeCombined()const{return wc;}
    bool ownerUncached()const{return wc;}
    size_t bytes()const{return 128*4096;}
    int acquireDeviceWrites(size_t o,size_t l,unsigned phase) {
        assert(phase==5);
        ++gets;off=o;len=l;return 0;
    }
    int publishForDevice(size_t o,size_t l,bool w,bool,unsigned phase) {
        assert(phase==3 || (!imp && phase==5));
        ++sends;off=o;len=l;write=w;return 0;
    }
};
struct NativeAdrenoVm {
    bool attached_=true,poisoned_=false,distrust_write_combined_=false;
    struct Mapping {Buffer *memory;unsigned writeback,permissions;Link ownedLink;bool deviceOnly=false;unsigned shareability=3;};
    Mapping mappings_[128]{};
    List owned_{};
    size_t high_=128,objects_=6;
    bool qualified=false;
    bool coherentMapping(const Mapping &m)const{return nx769j_coherence::skip(m,qualified);}
    int fail(int reason){return reason;}
    Mapping *find(uint64_t h){return h && h<=128 && mappings_[h-1].memory?&mappings_[h-1]:nullptr;}
    int exposeToCpu(uint64_t);
    int maintainPlan(const Plan &,bool);
};
#include "vm.inc"
int main() {
    NativeAdrenoVm vm;
    auto slot=[&](unsigned i)->Link&{return vm.mappings_[i].ownedLink;};
    Buffer a{false},b{false},dead{false},read{true},write{true},other{true};
    vm.mappings_[0]={&a,0,3,{}};
    vm.mappings_[125]={&b,0,1,{}};
    vm.mappings_[3]={&dead,0,3,{}};
    vm.mappings_[4]={&read,0,1,{}};
    vm.mappings_[5]={&write,0,3,{}};
    vm.mappings_[6]={&other,0,3,{}};
    vm.owned_.add(0,slot);
    vm.owned_.add(3,slot);
    vm.owned_.add(125,slot);
    assert(vm.owned_.remove(3,slot));
    assert(!vm.owned_.remove(3,slot));
    Range r[]={{105,8,Read|2},{106,4,Write|2},{105,9,Read|3},{105,17,Read|1}};
    auto resolve=[&](Range &range) {
        if(range.handle<100)return false;
        range.handle-=100;
        auto *m=vm.find(range.handle);
        return m && m->memory->imported() && range.valid(m->memory->bytes()) &&
            (!(range.access&Write) || (m->permissions&2));
    };
    Plan plan{};
    assert(!plan.resolve(1,4,r,resolve));
    assert(!plan.resolve(3,61,r,resolve));
    for(auto bad : {Range{105,0,Write|1},Range{105,128,Read|1},Range{105,127,Read|2},
                    Range{105,0,Read},Range{105,0,1},Range{101,0,Read|1},Range{200,0,Read|1},
                    Range{106,UINT32_MAX,Read|Pages}}) {
        assert(!plan.resolve(3,1,&bad,resolve) && !plan.complete);
        assert(vm.maintainPlan(plan,false)==kIOReturnNotReady);
    }
    assert(plan.resolve(3,4,r,resolve) && plan.count==3);
    assert(vm.maintainPlan(plan,false)==0);
    assert(a.sends==1 && b.sends==1 && !dead.sends && !other.sends);
    assert(read.sends==2 && !read.write && write.sends==1 && write.write);
    assert(vm.maintainPlan(plan,true)==0);
    assert(a.sends==2 && b.sends==1 && !other.gets && !read.gets);
    assert(write.gets==1 && write.off==4*4096 && write.len==8192);
    assert(nx769j_gpu_access_stats[2]==28 && nx769j_gpu_access_stats[3]==8);
    assert(nx769j_gpu_access_stats[6]==5 && nx769j_gpu_access_stats[8]==128);
    assert(plan.resolve(3,0,nullptr,resolve) && plan.complete && !plan.count);
    assert(vm.maintainPlan(plan,false)==0 && a.sends==3 && b.sends==2 && !other.sends);
    // Keep the conservative path until the hardware controls have passed.
    vm.mappings_[125].writeback=1;
    assert(vm.maintainPlan(plan,false)==0 && b.sends==3);
    vm.qualified=true;
    assert(vm.maintainPlan(plan,false)==0 && b.sends==3 && native_adreno_coherent_skips[2]==1);
    vm.mappings_[125].shareability=2;
    assert(vm.maintainPlan(plan,false)==0 && b.sends==4);
    vm.mappings_[125].shareability=3;
    vm.mappings_[125].permissions=3;
    assert(vm.maintainPlan(plan,false)==0 && b.sends==5);
    assert(vm.owned_.remove(0,slot) && vm.owned_.remove(125,slot) && !vm.owned_.head);
    vm.mappings_[3].deviceOnly=true;
    assert(vm.maintainPlan(plan,false)==0 && vm.maintainPlan(plan,true)==0 && !dead.sends);
    assert(vm.exposeToCpu(5)==kIOReturnBadArgument && vm.exposeToCpu(99)==kIOReturnBadArgument);
    assert(vm.exposeToCpu(4)==0 && vm.exposeToCpu(4)==0 && dead.gets==1);
    assert(!vm.mappings_[3].deviceOnly && vm.owned_.head==4 && !slot(3).next);
    assert(vm.maintainPlan(plan,false)==0 && vm.maintainPlan(plan,true)==0 && dead.sends==2);
    assert(plan.resolve(3,1,r,resolve));
    vm.mappings_[4].memory=nullptr;
    assert(vm.maintainPlan(plan,false)==ArmSmmu4KStateMismatch);
}
"""


class JobAccessTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("NX769J_ADRENO_VM"), "requires the staged Adreno740 tree")
    def test_fragmented_dma_ranges(self):
        source = Path(os.environ["NX769J_ADRENO_VM"]).with_name("NativeAdrenoCpu.cpp").read_text()
        i = source.index("IOReturn NativeAdrenoMaintainSpans")
        body = source[i:source.index("/* A user BO", i)]
        # Replace only privileged instructions. Keep page selection, DRAM
        # bounds, preemption, barrier placement and error paths intact.
        body = re.sub(r'__asm__ volatile\("mrs .*?;', 'ctr=4ull<<16;', body)
        body = body.replace('__asm__ volatile("dsb sy":::"memory");', 'barrier();')
        for n, instruction in enumerate(("cvac", "civac", "ivac")):
            body = body.replace('__asm__ volatile("dc ' + instruction + ', %0"::"r"(address):"memory");',
                                f'trace({n},address);')
        self.assertNotIn("__asm__", body)
        program = r"""
#include <cstdint>
#include <cassert>
#include <cstddef>
using vm_offset_t=uintptr_t;
using IOReturn=int;
enum {kIOReturnSuccess=0,kIOReturnBadArgument=1,kIOReturnUnsupported=2};
enum NativeAdrenoCacheOperation {NativeAdrenoClean,NativeAdrenoCleanInvalidate,NativeAdrenoInvalidate};
struct NativeAdrenoPhysicalSpan {uint64_t offset,physical,bytes;};
constexpr uint64_t P=4096, gPhysBase=P*16, gPhysSize=P*512;
static unsigned guards,barriers,lines,wanted;
static bool pinned;
static uint64_t failPage,expectedStep=2;
static uint64_t mach_absolute_time(){return 1;}
static void noteMaintenance(uint64_t,size_t){assert(!pinned);}
static void disable_preemption(){assert(!pinned);pinned=true;++guards;}
static void barrier(){assert(pinned);++barriers;}
static void enable_preemption(){assert(pinned && !(barriers&1));pinned=false;}
static uintptr_t phystokv(uint64_t pa){assert(pa>=gPhysBase);return pa==failPage?0:pa;}
static void trace(unsigned op,uintptr_t address){
    assert(pinned && (barriers&1) && op==wanted);
    assert(address==gPhysBase+(1+lines/64)*P*expectedStep+(lines%64)*64);
    ++lines;
}
""" + body + r"""
int main(){
    NativeAdrenoPhysicalSpan spans[132]{};
    for(unsigned j=0;j<132;++j)spans[j]={j*P,gPhysBase+2*j*P,P};
    for(wanted=0;wanted<3;++wanted){
        guards=barriers=lines=0;
        assert(!NativeAdrenoMaintainSpans(spans,132,P,129*P,NativeAdrenoCacheOperation(wanted)));
        assert(!pinned && guards==3 && barriers==6 && lines==129*64);
    }
    wanted=lines=0;
    failPage=spans[2].physical;
    assert(NativeAdrenoMaintainSpans(spans,132,P,2*P,NativeAdrenoClean)==2);
    assert(lines==64 && !pinned);
    assert(NativeAdrenoMaintainPhysicalPages(P,P,NativeAdrenoClean)==0 && lines==64);
    assert(NativeAdrenoMaintainPhysicalPages(1,P,NativeAdrenoClean)==1);
    assert(NativeAdrenoMaintainSpans(spans,132,132*P,P,NativeAdrenoClean)==1);
    assert(NativeAdrenoMaintainSpans(spans,132,SIZE_MAX-P+1,P,NativeAdrenoClean)==1);
    failPage=guards=barriers=lines=0;
    expectedStep=1;
    NativeAdrenoPhysicalSpan contiguous[]={{0,gPhysBase,3*P},{3*P,gPhysBase+3*P,128*P}};
    assert(!NativeAdrenoMaintainSpans(contiguous,2,P,128*P,NativeAdrenoClean));
    assert(lines==128*64 && guards==2 && barriers==4);
    contiguous[1].offset=4*P;
    lines=0;
    assert(NativeAdrenoMaintainSpans(contiguous,2,P,4*P,NativeAdrenoClean)==1);
    assert(lines==2*64 && guards==3 && barriers==6);
    assert(!pinned);
}
"""
        compiler = shutil.which("clang++") or shutil.which("g++")
        with tempfile.TemporaryDirectory() as work:
            Path(work, "batch.cpp").write_text(program)
            subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "batch.cpp", "-o", "batch.exe"], cwd=work, check=True)
            subprocess.run([str(Path(work, "batch.exe"))], cwd=work, check=True, timeout=10)

    def test_real_maintenance_body(self):
        compiler = shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            self.skipTest("C++ compiler unavailable")
        patch = (ROOT / "patches/drivers/Adreno740/nx769j-z-ios27-job-access.patch").read_text()
        additions = "\n".join(line[1:] for line in patch.splitlines() if line.startswith(("+", " ")))
        start = additions.index("IOReturn NativeAdrenoVm::exposeToCpu")
        body = additions[start:additions.index("\n}", additions.index("IOReturn NativeAdrenoVm::maintainPlan")) + 2]
        # Reconstruct the three R64 changes over the earlier access patch.
        # Check the resulting methods against the full staged driver when provided.
        coherent = (ROOT / "patches/drivers/Adreno740/nx769j-zzzz-ios27-coherence.patch").read_text()
        applied = 0
        for hunk in re.split(r"^@@ .*?@@.*?\n", coherent.split("--- a/NativeAdrenoUserClient.cpp")[0],
                             flags=re.MULTILINE)[1:]:
            before = "\n".join(line[1:] for line in hunk.splitlines() if line.startswith((" ", "-")))
            if before not in body:
                continue
            self.assertEqual(body.count(before), 1)
            after = "\n".join(line[1:] for line in hunk.splitlines() if line.startswith((" ", "+")))
            body = body.replace(before, after)
            applied += 1
        self.assertEqual(applied, 3)
        tree = os.environ.get("NX769J_ADRENO_VM")
        if tree:
            self.assertIn(body, Path(tree).read_text())
        with tempfile.TemporaryDirectory() as work:
            out = Path(work)
            (out / "vm.inc").write_text(body)
            (out / "test.cpp").write_text("#include <initializer_list>\n" + HARNESS)
            subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-I", str(ROOT / "package/gpu"), "test.cpp", "-o", "check.exe"],
                           cwd=out, check=True)
            subprocess.run([str(out / "check.exe")], cwd=out, check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()
