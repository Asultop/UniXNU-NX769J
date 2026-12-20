"""Model kernel slot leases around the actual NativeMetal conversion worker."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PATCHES = Path(__file__).resolve().parents[1] / "patches/nativemetal/ios27"


def postimage(name):
    diff = (PATCHES / name).read_text(encoding="utf-8")
    return "\n".join(line[1:] for line in diff.splitlines()
                     if line.startswith((" ", "+")) and not line.startswith("+++"))


def between(text, first, last):
    start = text.index(first)
    return text[start:text.index(last, start)]


PATCH = postimage("0021-nx769j-leased-scanout.patch")
BASE = postimage("0016-nx769j-native-present.patch")
HEADER = """
#include <cassert>
#include <cstdint>
#include <cstring>
#include <initializer_list>
#define getpagesize() 4096
#define nil nullptr
"""
MOCK = r"""
struct Meta { uint64_t token_id; void *cpu_ptr; };
struct NMV2NoCopyImportRoot {
    Meta _res;
    uint64_t _pageBase, _pinBytes;
    unsigned _gpuAccessMask;
};
struct NMV2Buffer {
    NMV2NoCopyImportRoot *_noCopyRoot;
    Meta _res;
    void *_noCopyPtr;
    uint64_t _noCopyLen;
    bool _isHostImport, _isGpuRo;
};
alignas(4096) static uint32_t pages[3][rounded(kBytes)/4];
static unsigned scenario, imports, warmups, frames, staging;
static Lease grant(unsigned i) {return {uint64_t(pages[i]), rounded(kBytes), i, 0};}
static NGPSwap swap{4,0x20000000,8960*2480,8960,1116,2480,NGP_RGBA16F_ENCODED,7};
struct Channel {
    Lease reply;
    unsigned queries=0;
    int invoke(unsigned method,const void *in,size_t n,void *out,size_t len) {
        ++queries;
        assert(method==0x7001 && n==8 && *(const uint64_t *)in==swap.sequence && len==24);
        *(Lease *)out=reply;
        return scenario==1;
    }
};
struct Worker {
    struct Source {uint64_t address, bytes; bool buffer;};
    Source sources[4]={};
    Staging mapped[3]={}, output{0x10000000,rounded(kBytes)};
    NMV2NoCopyImportRoot roots[3]={};
    NMV2Buffer objects[3]={},src{},probe{},normal{};
    NMV2Buffer *direct[3]={}, *sample=&probe,*target=&normal;
    bool verified[3]={};
    NMV2Buffer *source(const NGPSwap &) {return &src;}
    NMV2Buffer *import(const Lease &l) {
        ++imports;
        if(scenario==2)return nil;
        if(scenario==3)throw 3;
        auto &r=roots[l.slot];
        auto &obj=objects[l.slot];
        void *p=(void *)l.address;
        r={{1,p},l.address,l.bytes,3};
        obj={&r,{2,p},p,l.bytes,true,false};
        if(scenario==4)obj._isGpuRo=true;
        if(scenario==5)obj._isHostImport=false;
        if(scenario==6)obj._res.cpu_ptr=nullptr;
        if(scenario==7)r._pinBytes+=4096;
        if(scenario==8)r._gpuAccessMask=1;
        return &obj;
    }
    bool dispatch(NMV2Buffer *input,bool,uint32_t w,uint32_t h,uint32_t pitch,NMV2Buffer *out) {
        if(input==sample){
            ++warmups;
            assert(w==16 && h==8 && pitch==128 && out!=target);
            if(scenario==9)return false;
            auto *pixels=(uint32_t *)out->_noCopyPtr;
            pixels[0]=scenario==10?0:0xffff0000u;
            pixels[7*1116+15]=0xff0000ffu;
            return true;
        }
        assert(input==&src && w==1116 && h==2480 && pitch==8960);
        ++frames;
        if(out==target)++staging;
        return scenario!=11;
    }
"""
CHECKS = r"""
uint32_t run(Worker &p,Channel &c) {
    unsigned slot=kSlots;
    const auto result=p.present(c,swap,slot);
    return completionStatus(result,slot);
}
int main(){
    assert(validMode({1,1,1116,2480,4464,kBytes}));
    assert(rounded(kBytes)==11071488);
    Worker w{};
    Channel c{grant(0)};
    for(unsigned i:{0u,1u,2u,0u,1u,2u}){
        c.reply=grant(i);
        assert(run(w,c)==(0x4e580100u|i));
        ++swap.sequence;
    }
    assert(imports==3 && warmups==3 && frames==6 && !staging && c.queries==6);
    scenario=1;
    assert(run(w,c)==0 && staging==1 && c.queries==7); // cached buffer, no fresh grant
    scenario=0;
    for(unsigned i=0;i<8;i++){
        c.reply=grant(0);
        switch(i) {
        case 0:c.reply.slot=3;break;
        case 1:c.reply.address+=1;break;
        case 2:c.reply.bytes-=4096;break;
        case 3:c.reply.address=w.output.address;break;
        case 4:c.reply.address=swap.address;break;
        case 5:c.reply.address=grant(1).address;break;
        case 6:c.reply.address+=4096;break;
        case 7:c.reply.reserved=1;break;
        }
        assert(run(w,c)==0);
    }
    assert(imports==3 && staging==9 && warmups==3);
    c.reply=grant(2);
    for(scenario=1;scenario<=11;++scenario) {
        imports=frames=staging=warmups=0;
        Worker p{};
        auto status=run(p,c);
        if(scenario==9 || scenario==11){
            assert(status==14 && !staging && frames==unsigned(scenario==11));
        } else {
            assert(!status && frames==1 && staging==1 && warmups==unsigned(scenario==10));
        }
    }
    assert(completionStatus(15,0)==15);
    assert(completionStatus(0,3)==0);
    assert(completionStatus(0,99)==0);
}
"""


class LeasedScanout(unittest.TestCase):
    def test_imports_and_fallbacks(self):
        cxx = shutil.which("g++") or shutil.which("clang++")
        if not cxx:
            self.skipTest("C++17 compiler required")
        wire = between(BASE, "enum : uint32_t", "static uint64_t nowUs")
        wire += between(BASE, "static bool validMode", "class Presenter")
        wire += between(PATCH, "struct Lease", "class Presenter")
        body = between(PATCH, "    id<MTLBuffer> importLease(", "    id<MTLBuffer> source(")
        body += between(PATCH, "    uint32_t present(Channel", "\n};") + "\n};\n"
        # Replace only the Objective-C factory and type query. Keep the actual
        # NativeMetal import guards, per-slot cache, warm-up and dispatch policy.
        call = between(body, "[device newBufferWithBytesNoCopy:", "NMV2Buffer *buffer =")
        body = body.replace(call, "import(reply);\n        if (!object) return nil;\n        ")
        body = body.replace("id<MTLBuffer>", "NMV2Buffer *")
        body = body.replace("@try", "try").replace("@catch (NSException *exception)", "catch (...)")
        with tempfile.TemporaryDirectory() as tmp:
            source, exe = Path(tmp) / "lease.cpp", Path(tmp) / "lease.exe"
            source.write_text(HEADER + wire + MOCK + body + CHECKS, encoding="utf-8")
            subprocess.run([cxx, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                            str(source), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_retirement_and_no_cpu_output(self):
        self.assertIn("native->_fenceValue != 0 && native->_gpuFenceRetired", PATCH)
        self.assertIn("c.complete(s.sequence, completionStatus(result, directSlot), timing)", PATCH)
        self.assertIn("cb.status != MTLCommandBufferStatusCompleted", PATCH)
        self.assertIn("newBufferWithBytesNoCopy:p length:reply.bytes", PATCH)
        self.assertNotIn("[destination contents]", PATCH)
        self.assertNotIn("destination.contents", PATCH)
        self.assertNotIn("0x5343", PATCH)
        frame = between(PATCH, "uint32_t present(Channel", "\n};")
        self.assertLess(frame.index("dispatch(sample"), frame.index("pixels[0]"))
        self.assertLess(frame.index("dispatch(input"), frame.index("directSlot = reply.slot"))


if __name__ == "__main__":
    unittest.main()
