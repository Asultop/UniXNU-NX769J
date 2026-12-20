"""Test the real NX769J same-frame sample and 48-byte tunnel with host memory."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PATCH = Path(__file__).resolve().parents[1] / "patches/nativemetal/ios27/0031-ios27-pixel-proof.patch"
POST = "\n".join(row[1:] for row in PATCH.read_text(encoding="utf-8").splitlines()
                 if row.startswith((" ", "+")) and not row.startswith("+++"))
SOURCE = Path(os.environ.get("NX769J_PIXEL_SOURCE", "/mnt/d/Unixnu-build/native75/src"))
DRIVER = Path("objc/NativeAdrenoMetalV2")
HEADER = DRIVER / "NativeGopScanout.h"
CXX = shutil.which("clang++") or shutil.which("g++")


def between(text, first, last):
    a = text.index(first)
    return text[a:text.index(last, a)]


class PixelProof(unittest.TestCase):
    def test_optional_before_completion(self):
        self.assertLess(POST.index("diagnostic = c.invoke"), POST.index("presenter.prove("))
        self.assertLess(POST.index("c.invoke(0x7001, &proof"), POST.index("status = c.complete("))
        self.assertIn("!result && directSlot < kSlots && proofDue(++directFrames)", POST)
        self.assertIn("ticket && !diagnostic && retiredLease.slot == directSlot", POST)
        self.assertIn("retiredFence = 0;", POST)
        self.assertIn("retiredInput = input;", POST)
        self.assertIn("completionStatus(result, directSlot)", POST)
        self.assertNotIn(".contents", POST)
        self.assertIn("static_assert(sizeof(nx_proof) == 40)", POST)

    @unittest.skipUnless(CXX and (SOURCE / HEADER).is_file(), "set NX769J_PIXEL_SOURCE to R72a or R75")
    def test_real_mapping_checks_hashes_and_transport(self):
        with tempfile.TemporaryDirectory() as name:
            base = Path(name)
            source = base / HEADER
            source.parent.mkdir(parents=True)
            shutil.copyfile(SOURCE / HEADER, source)
            if "struct nx_proof" not in source.read_text(encoding="utf-8"):
                subprocess.run(["git", "apply", "--whitespace=error-all", str(PATCH)], cwd=base, check=True)
            text = source.read_text(encoding="utf-8")
            worker = between(text, "    static bool proofView(", "    uint32_t present(")
            worker = worker.replace("id<MTLBuffer>", "NMV2Buffer *")
            worker = worker.replace("![(id)object isKindOfClass:[NMV2Buffer class]]", "!object")
            parts = [
                PREAMBLE,
                between(text, "enum : uint32_t", "static uint64_t nowUs()"),
                between(text, "static bool validMapping(", "class Presenter {"),
                MOCKS,
                worker,
                "};\nstruct Sender { unsigned connection=1, selector=2;\n",
                between(text, "    uint32_t invoke(", "    bool connect("),
                "};\n",
                MAIN,
            ]
            exe = base / "sample"
            subprocess.run([CXX, "-std=c++20", "-Wall", "-Werror", "-Wno-unused-function",
                            "-Wno-unused-const-variable", "-I", str(SOURCE / DRIVER),
                            "-x", "c++", "-", "-o", str(exe)],
                           input="\n".join(parts), text=True, check=True)
            subprocess.run([str(exe)], cwd=base, check=True, timeout=15)


PREAMBLE = r"""
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include "NxNativeHalfCodes.h"
"""

MOCKS = r"""
struct Info { uint64_t token_id; void *cpu_ptr; };
struct Root {
    Info _res;
    uint64_t _pageBase, _pinBytes;
    unsigned _gpuAccessMask;
};
using NMV2NoCopyImportRoot = Root;
struct NMV2Buffer {
    Root *_noCopyRoot;
    Info _res;
    void *_noCopyPtr;
    uint64_t _noCopyLen;
    bool _isHostImport, _isGpuRo;
};
static nx_proof captured;
static unsigned invocations;
static uint32_t call(unsigned connection, unsigned selector, const void *p, size_t n,
                     void *out, size_t *len) {
    assert(connection==1 && selector==2 && n==48 && !out && !len);
    uint32_t header[2];
    std::memcpy(header, p, 8);
    assert(header[0]==0x4e544e4c && header[1]==0x7001);
    std::memcpy(&captured, static_cast<const uint8_t *>(p)+8, 40);
    ++invocations;
    return 0;
}
struct View {
    struct Entry { unsigned mapping; uint64_t address, bytes; NMV2Buffer *buffer; };
    Entry sources[4]{};
    Staging mapped[kSlots]{}, output{};
    NMV2Buffer *direct[kSlots]{};
    bool verified[kSlots]{};
    uint32_t retiredFence=1;
"""

MAIN = r"""
alignas(4096) static uint32_t src[8960*2480/4];
alignas(4096) static uint32_t dst[rounded(kBytes)/4], staging[rounded(kBytes)/4];

int main() {
    for (unsigned i=0; i<=99; ++i)
        assert(proofDue(i)==(i==1 || i==2 || i==3 || i==32 || i==64 || i==96));
    for (bool encoded : {false,true}) {
        NGPSwap s{0x102030405ULL, uintptr_t(src), sizeof(src), 8960, 1116, 2480,
                  encoded?NGP_RGBA16F_ENCODED:NGP_RGBA16F_LINEAR, 37};
        Lease lease{uintptr_t(dst),sizeof(dst),2,0};
        Root rootIn{{1,src},uintptr_t(src),sizeof(src),1};
        Root rootOut{{2,dst},uintptr_t(dst),sizeof(dst),3};
        NMV2Buffer input{&rootIn,{3,src},src,sizeof(src),true,true};
        NMV2Buffer output{&rootOut,{4,dst},dst,sizeof(dst),true,false};
        View v;
        v.sources[0]={s.reserved,s.address,s.bytes,&input};
        v.direct[2]=&output;
        v.verified[2]=true;
        v.mapped[2]={lease.address,lease.bytes};
        v.output={uintptr_t(staging),sizeof(staging)};
        nx_proof proof{};
        uint32_t hashSrc=2166136261u, hashDst=hashSrc;
        const auto *lut=encoded?native_half::kEncoded:native_half::kLinear;
        auto code=[lut](uint16_t h) -> uint32_t {
            if(h>0x7c00u) return 0;
            return uint32_t(std::upper_bound(lut,lut+255,h)-lut);
        };
        auto mix=[](uint32_t hash, uint32_t word){return uint32_t(uint64_t(hash^word)*16777619ull);};
        // Independent sample generator. Every word outside the sample remains a sentinel.
        std::memset(src,0xa5,sizeof(src));
        std::memset(dst,0x55,sizeof(dst));
        for(unsigned i=0;i<2790;++i) {
            unsigned x=16+64*(i%18),y=16*(i/18);
            uint32_t rg=(i*7919u+0x3c00u) ^ (i*613u<<16);
            uint32_t ba=(i*1291u+0x3000u) ^ (i*1117u<<16);
            if(i==0) { rg=0x7c003c00; ba=0xffff7e00; }
            src[2240*y+x*2]=rg;
            src[2240*y+x*2+1]=ba;
            uint32_t pixel=0xff000000u|code(rg)<<16|code(rg>>16)<<8|code(ba);
            dst[1116*y+x]=pixel;
            hashSrc=mix(mix(hashSrc,rg),ba);
            hashDst=mix(hashDst,pixel);
        }
        assert(v.prove(proof,s,lease,&input));
        assert(proof.sequence==s.sequence && proof.slot==2 && proof.samples==2790);
        assert(!proof.mismatches && proof.firstX==UINT32_MAX && proof.firstY==UINT32_MAX);
        assert(proof.srcHash==hashSrc && proof.dstHash==hashDst && proof.expectedHash==hashDst);
        dst[1116*32+80]^=0xff000000;
        dst[1116*2464+1104]^=1;
        assert(v.prove(proof,s,lease,&input));
        assert(proof.mismatches==2 && proof.firstX==80 && proof.firstY==32);
        assert(proof.srcHash==hashSrc && proof.dstHash!=hashDst && proof.expectedHash==hashDst);
        Sender sender;
        assert(sender.invoke(0x7001,&proof,sizeof(proof),nullptr,0)==0);
        assert(std::memcmp(&proof,&captured,sizeof(proof))==0);
        assert(sender.invoke(0x7001,&proof,41,nullptr,0)!=0);
        // A stale generation, a shifted or aliasing view or a missing retirement cannot be sampled.
        auto ok=[&]{return v.prove(proof,s,lease,&input);};
        ++s.reserved; assert(!ok()); --s.reserved;
        v.retiredFence=0; assert(!ok()); v.retiredFence=1;
        output._isGpuRo=true; assert(!ok()); output._isGpuRo=false;
        input._res.cpu_ptr=dst; assert(!ok()); input._res.cpu_ptr=src;
        rootOut._pinBytes+=4096; assert(!ok()); rootOut._pinBytes-=4096;
        s.stride=4464; assert(!ok()); s.stride=8960;
        v.mapped[1]=v.mapped[2]; assert(!ok()); v.mapped[1]={};
        v.verified[2]=false; assert(!ok()); v.verified[2]=true;
        lease.slot=3; assert(!ok()); lease.slot=2;
        lease.address+=4096; assert(!ok()); lease.address-=4096;
        v.mapped[2]={}; assert(!ok());
        std::printf("encoded=%d src=%08x expected=%08x samples=2790\n",encoded,hashSrc,hashDst);
    }
    assert(invocations==2);
}
"""


if __name__ == "__main__":
    unittest.main()
