"""Compile the NX769J VM maintenance method with a synthetic mapping table."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r"""
#include "Nx769jGpuAccess.h"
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
    struct Mapping {Buffer *memory;unsigned writeback,permissions;Link ownedLink;bool deviceOnly=false;};
    Mapping mappings_[128]{};
    List owned_{};
    size_t high_=128,objects_=6;
    bool coherentMapping(unsigned wb)const{return wb==1;}
    bool importedUntouched(Buffer *)const{return false;}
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
    def test_real_maintenance_body(self):
        compiler = shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            self.skipTest("C++ compiler unavailable")
        patch = (ROOT / "patches/drivers/Adreno740/nx769j-z-ios27-job-access.patch").read_text()
        additions = "\n".join(line[1:] for line in patch.splitlines() if line.startswith(("+", " ")))
        start = additions.index("IOReturn NativeAdrenoVm::exposeToCpu")
        body = additions[start:additions.index("\n}", additions.index("IOReturn NativeAdrenoVm::maintainPlan")) + 2]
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
