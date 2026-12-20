"""Exercise the method 19 BO extension using its actual kernel and Rust bodies."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
KERNEL = ROOT / "patches/drivers/Adreno740/nx769j-zzzzzz-ios27-owned.patch"
RUST = ROOT / "patches/nativemetal/ios27/0026-ios27-owned-bo.patch"


def body(path, start, end):
    text = "\n".join(line[1:] for line in path.read_text(encoding="utf-8").splitlines()
                     if line.startswith((" ", "+")) and not line.startswith("+++"))
    return text[text.index(start):text.index(end, text.index(start))]


CPP = r"""
#include "Nx769jGpuAccess.h"
#include <cassert>
#include <cstdio>
using namespace nx769j_access;
using IOReturn = int;
enum { kIOReturnSuccess, kIOReturnNotReady, ArmSmmu4KStateMismatch, ArmSmmu4KIoError,
       NativeAdrenoPhaseComplete, NativeAdrenoPhaseSubmit };
constexpr unsigned ArmSmmu4KRead=1, ArmSmmu4KWrite=2;
uint64_t nx769j_gpu_access_stats[10]={};
#define IOLog std::printf
struct Buffer {
    unsigned pages;
    bool imp=false, wc=false;
    unsigned submit=0,retire=0;
    bool imported()const{return imp;}
    bool system()const{return true;}
    bool writeCombined()const{return wc;}
    size_t bytes()const{return size_t(pages)*4096;}
    int publishForDevice(size_t off,size_t n,bool writes,bool,unsigned phase) {
        assert(off==0 && n==bytes());
        if(phase==NativeAdrenoPhaseComplete) {
            assert(!imp && writes);++retire;
        } else ++submit;
        return 0;
    }
    int acquireDeviceWrites(size_t off,size_t n,unsigned phase) {
        assert(imp && !off && n==bytes() && phase==NativeAdrenoPhaseComplete);
        ++retire;
        return 0;
    }
};
struct NativeAdrenoVm {
    bool attached_=true, poisoned_=false, distrust_write_combined_=false;
    unsigned high_=512,legacy=0;
    struct Mapping {
        Buffer *memory=nullptr;
        unsigned jobs=1, permissions=3;
        bool deviceOnly=false,coherent=false;
    } m[8];
    Mapping *find(uint64_t h){return h>=11 && h<=18 ? &m[h-11]:nullptr;}
    bool coherentMapping(const Mapping& v) {return v.coherent;}
    int fail(int x){return x;}
    int describe(uint64_t h,uint64_t *,size_t *n,unsigned *p) {
        Mapping *v=find(h);
        if(!v || !v->memory)return 1;
        *n=v->memory->bytes();*p=v->permissions;return 0;
    }
    int maintainPlan(const Plan &,bool){++legacy;return 0;}
    int maintainJob(const Plan &,bool);
};
#include "maintain.inc"

struct Client {
    struct Entry {
        Buffer memory;
        uint64_t mapped;
        bool imported=false,mapped_state=true,unreleasable=false;
    } entries[8]={
        {{5425,true},11,true},{{2703,true},12,true},
        {{16},13},{{64},14},{{1024},15},{{32},16},{{96},17},{{8},18}
    };
    struct {
        unsigned flags=3|Owned,count=6;
        Range ranges[6]={{1,0,Read|5425},{2,0,Read|Write|2703},{3,0,Read|16},
                         {4,0,Read|64},{5,0,Read|1024},{6,0,Read|Write|32}};
        struct {
            unsigned buffer_count=1;
            struct {unsigned handle=5;} buffers[1];
        } base;
    } packet_;
    NativeAdrenoVm *vm_;
    Plan plan_{};
    explicit Client(NativeAdrenoVm &v):vm_(&v) {
        for(unsigned i=0;i<8;i++) v.m[i].memory=&entries[i].memory;
    }
    Entry *find(uint64_t h){return h>=1 && h<=8 ? &entries[h-1] : nullptr;}
    bool resolve() {
        bool manifest=true;
#include "resolve.inc"
            plan_.complete=false;
        }
        return plan_.complete;
    }
};
int main() {
    NativeAdrenoVm vm;
    Client c(vm);
    auto &p=c.packet_;
    auto &e=c.entries;
    auto &plan=c.plan_;
    const auto original=p;
    assert(c.resolve() && plan.owned && plan.count==6);
    assert(vm.maintainJob(plan,false)==0 && vm.maintainJob(plan,true)==0);
    for(unsigned i=0;i<6;i++) {
        assert(e[i].memory.submit==1);
        assert(e[i].memory.retire==unsigned(i==1 || i==5));
    }
    assert(!e[6].memory.submit && !e[7].memory.submit);
    assert(nx769j_gpu_access_stats[4]==4*(16+64+1024+32));
    assert(nx769j_gpu_access_stats[5]==4*32 && nx769j_gpu_access_stats[6]==6);
    vm.m[2].coherent=true;vm.m[3].deviceOnly=true;
    assert(!vm.maintainJob(plan,false) && e[2].memory.submit==1 && e[3].memory.submit==1);
    vm.m[4].jobs=0;
    assert(vm.maintainJob(plan,false)==ArmSmmu4KStateMismatch);
    vm.m[4].jobs=1;
    p.count=2;p.flags=3;
    assert(c.resolve() && !plan.owned && !vm.maintainJob(plan,false) && vm.legacy==1);
    p=original;p.flags=3;assert(!c.resolve());
    p=original;p.flags|=4;assert(!c.resolve());
    p=original;p.count=61;assert(!c.resolve());
    p=original;p.ranges[2]=p.ranges[3];assert(!c.resolve());
    p=original;p.ranges[3].offset=1;p.ranges[3].access=Read|63;assert(!c.resolve());
    p=original;p.base.buffers[0].handle=7;assert(!c.resolve());
    p=original;p.base.buffer_count=2;assert(!c.resolve());
    p=original;p.ranges[1].access=Read|2703;assert(!c.resolve());
    p=original;p.ranges[0].handle=90;assert(!c.resolve());
    p=original;vm.m[1].permissions=1;assert(!c.resolve());
    vm.m[1].permissions=3;e[3].unreleasable=true;assert(!c.resolve());
    e[3].unreleasable=false;assert(c.resolve());
}
"""

RS = r"""
use std::collections::HashMap;
mod access_flags {pub const PAGE_COUNT_MASK:u32=0x3fffffff;}
struct Ring {handle:u64,iova:u64,size_bytes:usize,as_generation:u64}
struct Bo {handle:u64,size_bytes:u64,is_imported:bool}
struct Token {id:u64}
struct Lease {token:Token,is_write:bool}
struct Seg {ib2_words:Vec<u32>,ib2_patches:Vec<u32>}
struct Sub {buffers:[Ring;1]}
struct Params {flags:u32}
struct Dev {params:Params,pm4_ring:Option<Ring>,bos:HashMap<u64,Bo>,address_space_generation:u64}
impl Dev {
    fn pack(&self, leases:&[Lease],valid:bool,use_ring:bool,cap:usize,has_ib2:bool) -> (u32,Vec<(u64,u32,bool,u64)>) {
        let nx_scanout=true;
        let kernel_has_seed=false;
        let imports_all_valid=valid;
        let max_entries=cap;
        let segments=[Seg{ib2_words:if has_ib2{vec![22]}else{vec![]},ib2_patches:vec![]}];
        let mut resolved_imports=vec![(11,5425,false,0),(12,2703,true,0)];
        let scoped_imports=Some(leases);
        let ring_commit=if use_ring{Some((256,64,320))}else{None};
        let sub=Sub{buffers:[Ring{handle:15,iova:0x1100,size_bytes:4096,as_generation:1}]};
        let uploaded=vec![(15,0,0,0,65536)];
        include!("owned.inc");
        (nx_flags,resolved_imports)
    }
}
fn main(){
    let mut d=Dev{params:Params{flags:1<<24},address_space_generation:1,
        pm4_ring:Some(Ring{handle:15,iova:0x1000,size_bytes:4194304,as_generation:1}),
        bos:HashMap::new()};
    let mut roots=vec![];
    for id in 1..5 {
        roots.push(Lease{token:Token{id},is_write:id==2});
        d.bos.insert(id,Bo{handle:10+id,size_bytes:4096*id,is_imported:id<3});
    }
    let (flags,ring)=d.pack(&roots,true,true,60,false);
    assert_eq!(flags,1<<24);
    assert_eq!(ring[2..],[(13,3,false,0),(14,4,false,0),(15,1024,false,0)]);
    assert_eq!(d.pack(&roots,true,false,60,false).1[4],(15,16,false,0));
    assert_eq!(d.pack(&roots,false,false,60,false).0,0);
    assert_eq!(d.pack(&roots,true,true,4,false).1.len(),2);
    assert_eq!(d.pack(&roots,true,true,5,false).1.len(),5);
    assert_eq!(d.pack(&roots,true,true,60,true).0,0);
    d.address_space_generation+=1;
    assert_eq!(d.pack(&roots,true,true,60,false).0,0);
    d.params.flags=8;
    assert_eq!(d.pack(&roots,true,false,60,false).1.len(),2);
    d.params.flags=1<<24;
    roots.push(Lease{token:Token{id:6},is_write:false});
    assert_eq!(d.pack(&roots,true,false,60,false).0,0);
}
"""


class OwnedBo(unittest.TestCase):
    def test_plan_and_cache_maintenance(self):
        compiler = shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            self.skipTest("requires a C++17 compiler")
        maintain = body(KERNEL, "IOReturn NativeAdrenoVm::maintainJob", "bool NativeAdrenoVm::surfaceWrites")
        resolve = body(KERNEL, "nx769j_access::Scanout scope", "++invalidCount_;")
        if os.environ.get("NX769J_ADRENO_VM"):
            vm = Path(os.environ["NX769J_ADRENO_VM"]).read_text()
            if "NativeAdrenoVm::maintainJob" in vm:
                self.assertIn(maintain, vm)
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/"maintain.inc").write_text(maintain)
            (Path(d)/"resolve.inc").write_text(resolve)
            (Path(d)/"fixture.cpp").write_text(CPP)
            exe = Path(d)/"fixture.exe"
            subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-I", str(ROOT/"package/gpu"), "fixture.cpp", "-o", str(exe)], cwd=d, check=True)
            subprocess.run([str(exe)], cwd=d, check=True, timeout=10)

    def test_owned_wire(self):
        compiler = shutil.which("rustc")
        if not compiler:
            self.skipTest("requires rustc")
        wire = body(RUST, "let mut nx_flags", "let mut complete = imports_all_valid;")
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/"fixture.rs").write_text(RS.replace('include!("owned.inc");', wire))
            exe = Path(d)/"wire.exe"
            subprocess.run([compiler, "--edition=2021", "-Dwarnings", "fixture.rs",
                            "-o", str(exe)], cwd=d, check=True)
            subprocess.run([str(exe)], cwd=d, check=True, timeout=10)

    def test_dispatch_eligibility(self):
        patch = RUST.read_text()
        for token in ("_nxConversionOnly && _diagDispatchCount == 1", "nx_scanout && has_compute && !has_render",
                      "metal_plan::ACCESS_EXEC", "prof_ts_va == 0", "oq_scratch.is_none()",
                      "!nx_scanout && !vsc_disabled", "!nx_scanout && !lrz_disabled"):
            self.assertIn(token, patch)
        self.assertEqual(patch.count("+        self.submit_ibs_internal(false,"), 4)


if __name__ == "__main__":
    unittest.main()
