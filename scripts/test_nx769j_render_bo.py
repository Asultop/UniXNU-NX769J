"""Compile the R72 production packet encoder, resolver and maintenance loop."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "patches/drivers/Adreno740/nx769j-zzzzzzzzz-ios27-render.patch"
RUST = ROOT / "patches/nativemetal/ios27/0029-ios27-render-bo.patch"


def section(path, begin, end):
    text = "\n".join(line[1:] for line in path.read_text(encoding="utf-8").splitlines()
                     if line.startswith((" ", "+")) and not line.startswith("+++"))
    return text[text.index(begin):text.index(end, text.index(begin))]


RS = r"""
use std::io::Write;
#[derive(Clone,Copy,Default,PartialEq,Debug)]
struct IB { handle:u64, iova:u64, bytes:u64 }
struct NativeAdrenoAbiSubmit { buffer_count:u32, buffers:[IB;128] }
type NmResourceToken=u64;
#[derive(Clone,Copy)]
struct Addr { va:u64, size_bytes:u64, address_space_generation:u64 }
#[derive(Clone,Copy)]
pub struct Desc { token:NmResourceToken, gpu_addr:Addr }
struct Lease { token:u64, is_write:bool }
struct Backend;
impl Backend {
    fn bo_descriptor(&self,token:u64)->Option<Desc>{
        if token==0 || token>5{return None;}
        Some(Desc{token, gpu_addr:Addr{va:token<<20,size_bytes:0x100000,address_space_generation:2}})
    }
}
type Arena=(u64,u64,u64,u32);
struct Device { backend:Backend,lrz_scratch_bo:Option<Arena>, vsc_bo:Option<Arena> }
impl Device {
    fn root_bo_token(&self,t:u64)->u64 { t }
}
struct Submitted;
impl Submitted {
    fn leases(&self)->[(u64,u32);1] {[(1,metal_plan::ACCESS_EXEC)]}
}
mod metal_plan {
    pub const ACCESS_EXEC:u32=4;
    pub struct Op { pub opcode:u16 }
    pub struct PreparedVecs { pub resources:Vec<super::Desc>,pub commands:Vec<Op> }
}
include!("wire.rs");
include!("commands.rs");
fn eligible(fail:u32)->Option<[Option<u64>;3]> {
    let g=Device{backend:Backend,lrz_scratch_bo:Some((2,2,2<<20,16384)),
        vsc_bo:Some((if fail==3{1}else{2},3,3<<20,65536))};
    let as_gen=2;
    let (has_render,has_compute)=(true,false);
    let prepared_submit=Submitted;
    let mut item=g.backend.bo_descriptor(1).unwrap();
    if fail==1 {item.gpu_addr.va+=4096;}
    let recycled_vecs=metal_plan::PreparedVecs{resources:vec![item],
        commands:vec![metal_plan::Op{opcode:if fail==2{52}else{40}}]};
    let nx_direct=nx_direct_commands(&recycled_vecs,1);
    let scoped_imports=[Lease{token:1,is_write:fail!=5}];
    let oq_scratch=Some((1,1u64<<20,4096u32));
    let lrz_scratch_va=if fail==6{0}else{2u64<<20};
    let lrz_scratch_bytes=16384u32;
    let (vsc_bo_va,vsc_bo_bytes)=(3u64<<20,65536u32);
    let prof_ts_va=4u64<<20;
    let prof_ts_tok=if fail==4{None}else{Some(4u64)};
    RENDER_CHECK
    render
}
fn main(){
    assert_eq!(eligible(0),Some([Some(2),Some(3),Some(4)]));
    for i in 1..=6 {assert!(eligible(i).is_none());}
    for (op,ok) in [(11,true),(41,true),(12,false),(53,false),(63,false),(31,false)] {
        let p=metal_plan::PreparedVecs{commands:vec![metal_plan::Op{opcode:op}],
            resources:vec![Backend.bo_descriptor(1).unwrap()]};
        assert_eq!(nx_direct_commands(&p,1),ok);
        assert!(!nx_direct_commands(&p,2));
    }
    let mut s=NativeAdrenoAbiSubmit{buffer_count:1,buffers:[IB::default();128]};
    let first=IB{handle:7,iova:0x100000000,bytes:124};
    s.buffers[0]=first;
    assert_eq!(NX_RENDER,33554432);
    assert!(!nx_pack_roots(&mut s,&mut vec![0]));
    assert!(!nx_pack_roots(&mut s,&mut (1..=381).collect()));
    assert!(nx_pack_roots(&mut s,&mut (1..=380).collect()));
    assert_eq!(s.buffers[127].bytes,380);
    s.buffer_count=128;
    assert!(!nx_pack_roots(&mut s,&mut vec![3]));
    s.buffer_count=3;
    s.buffers[1]=first; // another command referencing the same ring
    s.buffers[2]=IB{handle:8,iova:0x100004000,bytes:4080};
    assert!(nx_pack_roots(&mut s,&mut vec![5,2,4,3,5,1,6]));
    assert_eq!(s.buffers[0],first);
    assert_eq!(s.buffers[1],first);
    let mut f=std::fs::File::create("fixture.bin").unwrap();
    for b in s.buffers {
        for n in [b.handle,b.iova,b.bytes]{f.write_all(&n.to_le_bytes()).unwrap();}
    }
}
"""

CPP = r"""
#include "Nx769jGpuAccess.h"
#include "Nx769jGpuCoherence.h"
#include <initializer_list>
#include <cstdio>
#include <cassert>
using namespace nx769j_access;
using IOReturn=int;
enum { kIOReturnSuccess,kIOReturnNotReady,ArmSmmu4KStateMismatch,ArmSmmu4KIoError,
       NativeAdrenoPhaseComplete,NativeAdrenoPhaseSubmit,ArmSmmu4KWrite=2 };
uint64_t nx769j_gpu_access_stats[10]={};
unsigned native_adreno_io_coherent=1, barriers=0;
#define __builtin_arm_dsb(x) do { assert((x)==15);++barriers; } while(0)
#define IOLog std::printf
struct IB { uint64_t handle,iova,bytes; };
struct Memory {
    bool imp=false, wc=false;
    unsigned pub=0,acq=0;
    bool imported()const{return imp;}
    bool system()const{return true;}
    bool writeCombined()const{return wc;}
    size_t size=4096;
    bool uncached=false,leased=false;
    bool ownerUncached()const{return uncached;}
    uint64_t leasedPa()const{return leased?4096:0;}
    size_t bytes()const{return size;}
    int publishForDevice(size_t off,size_t len,bool,bool,unsigned phase) {
        assert(!off && len==size);
        if(phase==NativeAdrenoPhaseComplete){assert(!imp);++acq;}else ++pub;
        return 0;
    }
    int acquireDeviceWrites(size_t off,size_t len,unsigned phase) {
        assert(!off && len==4096 && imp && phase==NativeAdrenoPhaseComplete);
        ++acq;return 0;
    }
};
struct NativeAdrenoVm {
    struct Mapping {
        Memory *memory=nullptr;
        unsigned jobs=1,permissions=3;
        unsigned writeback=0,shareability=2;
        bool coherent=false,deviceOnly=false;
    };
    Mapping map[12];
    Memory mem[12];
    unsigned legacy=0, high_=1024;
    bool attached_=true,poisoned_=false,distrust_write_combined_=false;
    Mapping *find(uint64_t m){return m<12 ? &map[m] : nullptr;}
    bool coherentMapping(const Mapping &m){return m.coherent;}
    int maintainJob(const Plan &,bool){++legacy;return 0;}
    int maintainRenderJob(const Plan &,bool);
    int fail(int r){return r;}
};
#include "vm.inc"
int main(){
    NativeAdrenoVm vm;
    for(unsigned i=0;i<12;++i)vm.map[i].memory=&vm.mem[i];
    vm.mem[9].imp=vm.mem[10].imp=true;
    vm.map[5].coherent=true;
    vm.map[6].deviceOnly=true;
    vm.map[7].permissions=1;
    vm.mem[8].wc=true;
    IB ib[128]{};
    auto *file=std::fopen("fixture.bin","rb");
    assert(file && std::fread(ib,sizeof(ib),1,file)==1);
    std::fclose(file);
    Plan p{};
    Range imports[]={{9,0,Read|1},{10,0,Read|Write|1}};
    auto ok=[](Range &){return true;};
    assert(p.resolve(3,2,imports,ok));
    auto lookup=[](uint64_t raw,uint64_t &m) {
        m=raw;return raw>0 && raw<=8;
    };
    assert(p.render.resolve(ib,3,lookup) && p.render.count==8);
    for(unsigned i=0;i<8;++i)assert(p.render.handles[i]==i+1);
    assert(!vm.maintainRenderJob(p,false));
    assert(!vm.maintainRenderJob(p,true));
    assert(vm.mem[1].pub && vm.mem[1].acq);
    assert(!vm.mem[5].pub && !vm.mem[6].pub);
    assert(vm.mem[7].pub && !vm.mem[7].acq && vm.mem[8].pub && !vm.mem[8].acq);
    assert(vm.mem[9].pub && !vm.mem[9].acq && vm.mem[10].pub && vm.mem[10].acq);
    assert(!vm.mem[11].pub && !vm.mem[11].acq); // unrelated resident mapping
    assert(nx769j_gpu_access_stats[4]==24 && nx769j_gpu_access_stats[5]==16);
    assert(barriers==0);
    auto &large=vm.mem[2];
    auto &view=vm.map[2];
    for(unsigned mask=0;mask<512;++mask){
        large.size=mask&1?1044480:1048576;
        large.uncached=mask&2;
        large.imp=mask&4;
        large.leased=mask&8;
        large.wc=mask&16;
        view.writeback=mask&32?0:1;
        view.shareability=mask&64?2:3;
        view.permissions=mask&128?1:3;
        assert(nx769j_coherence::renderResident(view,mask&256?0:1)==(mask==0));
    }
    large=Memory{};
    large.size=1048576;
    view.permissions=3;view.shareability=3;view.writeback=1;
    for(unsigned passed:{1u,0u}){
        native_adreno_io_coherent=passed;
        assert(!vm.maintainRenderJob(p,false));
        assert(!vm.maintainRenderJob(p,true));
        assert(large.pub==1-passed && large.acq==1-passed && barriers==2);
    }
    vm.map[4].jobs=0;
    assert(vm.maintainRenderJob(p,false)==ArmSmmu4KStateMismatch);
    assert(!p.render.resolve(ib,0,lookup));
    assert(!p.render.resolve(ib,128,lookup));
    ib[3].bytes=1; // duplicate root
    assert(!p.render.resolve(ib,3,lookup) && !p.render.count);
    ib[3].bytes=2;ib[3].iova=0;
    assert(!p.render.resolve(ib,3,lookup) && !p.render.count);
    ib[3].iova=1;ib[2].handle=9; // imported IB
    assert(!p.render.resolve(ib,3,lookup) && !p.render.count);
    ib[2].handle=8;ib[3].handle=0x4e58524dffffffffULL;
    assert(!p.render.resolve(ib,3,lookup) && !p.render.count);
    assert(!vm.maintainRenderJob(p,false) && vm.legacy==1);
    ib[3].handle=0x4e58524d00000006ULL;
    assert(p.render.resolve(ib,3,lookup));
    assert(p.resolve(3,2,imports,ok) && !p.render.count);
}
"""


class RenderBuffers(unittest.TestCase):
    def test_rust_packet_to_native_cache_phases(self):
        cxx = shutil.which("clang++") or shutil.which("g++")
        rust = shutil.which("rustc")
        if not rust or not cxx:
            self.skipTest("Requires Rust and C++17")
        vm = section(DRIVER, "IOReturn NativeAdrenoVm::maintainRenderJob", "// Both phases use")
        if os.environ.get("NX769J_ADRENO_VM"):
            staged = Path(os.environ["NX769J_ADRENO_VM"]).read_text()
            if "NativeAdrenoVm::maintainRenderJob" in staged:
                self.assertIn(vm, staged)
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            (d/"wire.rs").write_text(section(RUST, "const NX_RENDER:", "#[derive(Debug)]"))
            (d/"commands.rs").write_text(section(RUST, "fn nx_direct_commands(", "fn batch_commit_impl("))
            scope = section(RUST, "let render = (||", "let r = g.backend.submit_nx_scanout_segments(")
            (d/"test.rs").write_text(RS.replace("RENDER_CHECK", scope))
            (d/"test.cpp").write_text(CPP)
            (d/"vm.inc").write_text(vm)
            for cmd in ([rust, "--edition=2021", "-Dwarnings", "test.rs", "-o", str(d/"wire.exe")],
                        [str(d/"wire.exe")],
                        [cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", str(ROOT/"package/gpu"),
                         "test.cpp", "-o", str(d/"cache.exe")],
                        [str(d/"cache.exe")]):
                subprocess.run(cmd, cwd=d, check=True, timeout=20)

    def test_explicit_holds_and_legacy_fallback(self):
        text = DRIVER.read_text()
        self.assertIn("nx769j_access::Max+nx769j_access::RenderMax", text)
        self.assertIn("if(!ib)handles[handle_count++]=handle", text)
        self.assertIn("plan.render.count)return maintainJob(plan,completion)", text)
        self.assertIn("!entry || entry->imported || !entry->mapped_state || entry->unreleasable", text)
        self.assertIn("render?3u:packet_.flags", text)
        self.assertIn("plan_.render.resolve", text)


if __name__ == "__main__":
    unittest.main()
