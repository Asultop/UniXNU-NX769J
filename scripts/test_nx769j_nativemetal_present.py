"""Check the NativeMetal-only R54 display transport and conversion kernel."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches/nativemetal/ios27/0016-nx769j-native-present.patch'


def added_source(name):
    text = PATCH.read_text(encoding='utf-8')
    marker = '+++ b/objc/NativeAdrenoMetalV2/' + name + '\n'
    block = text.split(marker)[1].split('\n--- ')[0]
    return '\n'.join(line[1:] for line in block.splitlines() if line.startswith('+')) + '\n'


# Exercise the actual MSL arithmetic as portable scalar C++. Only the address
# spaces and argument attributes change. The Metal compiler runs on the Mac.
PRELUDE = r"""
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <vector>
using uint = uint32_t;
struct uint2 { uint x,y; };
struct uint4 { uint x,y,z,w; };
#define getpagesize() 4096
"""

MAIN = r"""
int main() {
    const NGPMode mode{1,1,1116,2480,4464,11070720};
    assert(validMode(mode));
    auto wrong=mode;
    wrong.stride=4480;
    assert(!validMode(wrong));
    const Staging out{0x10000000,11071488};
    assert(validMapping(out));
    assert(!validMapping({out.address,out.bytes-1}));
    assert(!validMapping({out.address+1,out.bytes}));
    NGPSwap s{1,0x20000000,8960*2480,8960,1116,2480,NGP_RGBA16F_ENCODED,1};
    assert(validFrame(s,out));
    s.format=NGP_RGBA16F_LINEAR;
    assert(validFrame(s,out));
    s.format=NGP_BGRX8888;
    assert(!validFrame(s,out));
    s.format=NGP_RGBA16F_ENCODED;
    s.stride=8927;
    assert(!validFrame(s,out));
    s.stride=8960;
    s.bytes=8960*2479+8928-1;
    assert(!validFrame(s,out));
    ++s.bytes;
    assert(validFrame(s,out));
    s.address=out.address;
    assert(!validFrame(s,out));
    s.address=UINT64_MAX-4095;
    assert(!validFrame(s,out));
    s.address=0x20000000;
    s.sequence=0;
    assert(!validFrame(s,out));
    assert(phaseTimes(100,120,132120,132125)==((13200u<<16)|2));
    assert(phaseTimes(100,0,0,320)==22);
    constexpr uint4 layout{1116,2480,8960/4,4464/4};
    std::vector<uint> src(layout.z*layout.y,0xabcd1234);
    std::vector<uint> dst(layout.w*layout.y+1,0x13572468);
    std::vector<uint> codes(65536);
    for(int encoded : {0,1}) {
        for(uint i=0;i<65536;i++)codes[i]=native_half::code(uint16_t(i),encoded);
        assert(codes[0]==0 && codes[0x3c00]==255 && codes[0x7c00]==255);
        assert(!codes[0xbc00] && !codes[0x7fff]);
        const auto *table=encoded?native_half::kEncoded:native_half::kLinear;
        auto expected=[&](uint16_t bits)->uint32_t {
            if(bits>0x7c00)return 0;
            return uint32_t(std::upper_bound(table,table+255,bits)-table);
        };
        for(uint i=0;i<65536;i++) {
            uint x=i%layout.x, y=i/layout.x;
            const uint16_t r=uint16_t(i), g=uint16_t(i+1479), b=uint16_t(i+4389);
            const auto offset=y*layout.z+x*2;
            src[offset]=r|(uint(g)<<16);
            src[offset+1]=b|(uint(65535-i)<<16);
            nx_present(src.data(),dst.data(),codes.data(),layout,{x,y});
            assert(dst[y*layout.w+x]==(0xff000000u|(expected(r)<<16)|(expected(g)<<8)|expected(b)));
        }
        const auto tail=(layout.y-1)*layout.z+(layout.x-1)*2;
        src[tail]=0x00003c00u;
        src[tail+1]=0;
        nx_present(src.data(),dst.data(),codes.data(),layout,{1115,2479});
        assert(dst[1116*2480-1]==0xffff0000u);
        nx_present(src.data(),dst.data(),codes.data(),layout,{1116,2479});
        nx_present(src.data(),dst.data(),codes.data(),layout,{0,2480});
        assert(dst.back()==0x13572468);
    }
}
"""


class NativePresenter(unittest.TestCase):
    def test_native_pipeline_and_synchronization(self):
        h = added_source('NativeGopScanout.h')
        for marker in ['0x4148', '"/usr/libexec/backboardd"', 'NxNativeScanoutMetallib.inc',
                       'newLibraryWithData:', 'newComputePipelineStateWithFunction:',
                       'entry.mapping == s.reserved',
                       'NX769J NATIVEPRESENT ready', 'if (status) return c.fail(status, 0);']:
            self.assertIn(marker, h)
        for forbidden in ['0x5343', 'newLibraryWithSource:', 'libvulkan', 'nmb_', 'Turnip', 'NBWaitInFlight']:
            self.assertNotIn(forbidden, h)
        steps = ['[cb commit]', '[cb waitUntilCompleted]', 'cb.status == MTLCommandBufferStatusCompleted']
        self.assertEqual([h.index(s) for s in steps], sorted(h.index(s) for s in steps))
        steps = ['c.startCall(0x7000', 'c.startCall(0x7001', 'presenter.warmup()',
                 'c.invoke(0x7002', 'presenter.present(s)', 'c.invoke(0x7001',
                 'c.complete(s.sequence, result, timing)']
        self.assertEqual([h.index(s) for s in steps], sorted(h.index(s) for s in steps))
        self.assertIn('GpuReport report = {s.sequence, 0, 2}', h)

    def test_release_follows_completion(self):
        cxx = shutil.which('g++') or shutil.which('clang++')
        if not cxx:
            self.skipTest('host C++17 compiler required')
        h = added_source('NativeGopScanout.h')
        wire = h[h.index('enum : uint32_t'):h.index('static uint64_t nowUs()')]
        wire += h[h.index('static constexpr uint32_t us16'):h.index('struct Channel')]
        wire += h[h.index('static bool validMode'):h.index('class Presenter')]
        # Retain the implementation's state machine. Replace the Objective-C
        # runtime syntax and platform calls with deterministic host stand-ins.
        serve = h[h.index('static void serve('):h.index('static void start(')]
        serve = serve.replace('id<MTLDevice>', 'int').replace('@autoreleasepool', '')
        serve = serve.replace('@try', 'try').replace('@catch (NSException *exception)', 'catch (...)')
        serve = re.sub(r'NSLog\(.*?\);', '(void)diagnostic;', serve, flags=re.S)
        serve = serve.replace('(void)diagnostic;', '(void)0;', 1)
        mock = r"""
static unsigned scenario, delivered, reports, completed, failed, retired;
static uint64_t nowUs() { static uint64_t t=100; return t+=200; }
struct Presenter {
    uint64_t beforeCommitUs=0,afterWaitUs=0;
    Presenter(int, Staging) {}
    uint32_t warmup() {return scenario==7 ? 7 : 0;}
    uint32_t present(const NGPSwap &s) {
        assert(s.sequence==42 && s.reserved==9 && !reports);
        if(scenario==15)throw 15;
        beforeCommitUs=nowUs(); afterWaitUs=nowUs(); retired++;
        return scenario==14 ? 14 : 0;
    }
};
struct Channel {
    unsigned selector=0;
    uint32_t startCall(unsigned method,void *out,size_t bytes) {
        if(method==0x7000) {
            assert(bytes==40); *(NGPMode *)out={1,1,1116,2480,4464,kBytes};return 0;
        }
        assert(method==0x7001 && bytes==16);
        *(Staging *)out={0x10000000,rounded(kBytes)};
        return 0;
    }
    uint32_t invoke(unsigned method,const void *in,size_t n,void *out,size_t len) {
        if(method==0x7002) {
            assert(n==8 && len==48 && ((const NGPWait *)in)->timeoutMs==500);
            if(delivered++)return 1;
            *(NGPSwap *)out={42,0x20000000,8960*2480,8960,1116,2480,scenario==12?1u:3u,9};return 0;
        }
        assert(method==0x7001 && n==16 && !out && !len);
        const auto &r=*(const GpuReport *)in;
        assert(r.sequence==42 && !r.gpuUs && r.valid==2 && !completed);
        reports++;
        return scenario==19 ? 1 : 0;
    }
    uint32_t complete(uint64_t sequence,uint32_t status,uint32_t timing) {
        assert(reports==1 && !completed && sequence==42);
        assert(status==(scenario==12 || scenario==14 || scenario==15 ? scenario : 0));
        if(!status)assert(retired==1 && timing==((20u<<16)|20));
        completed++;
        return scenario==17 ? 1 : 0;
    }
    void fail(uint32_t stage,uint32_t) {
        assert(!failed && (stage==7 || stage==11 || stage==17));
        failed=stage;
    }
};
"""
        checks = r"""
int main() {
    for(unsigned n : {0u,7u,12u,14u,15u,17u,19u}) {
        scenario=n;delivered=reports=completed=failed=retired=0;
        Channel channel;
        serve(channel,1);
        assert(completed==unsigned(n!=7));
        assert(reports==completed);
        if(n==7)assert(failed==7 && !delivered);
        if(n==17)assert(failed==17);
        if(n==0 || n==19)assert(failed==11 && completed==1);
    }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            src, exe = Path(tmp) / 'mock.cpp', Path(tmp) / 'mock.exe'
            src.write_text(PRELUDE + wire + mock + serve + checks, encoding='utf-8')
            subprocess.run([cxx, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                            str(src), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_wire_geometry_and_shader(self):
        cxx = shutil.which('g++') or shutil.which('clang++')
        if not cxx:
            self.skipTest('host C++17 compiler required')
        h = added_source('NativeGopScanout.h')
        wire = h[h.index('enum : uint32_t'):h.index('static uint64_t nowUs()')]
        wire += h[h.index('static constexpr uint32_t us16'):h.index('struct Channel')]
        wire += h[h.index('static bool validMode'):h.index('class Presenter')]
        metal = added_source('NxNativeScanout.metal')
        shader = re.sub(r'\[\[.*?\]\]', '', metal[metal.index('kernel void'):])
        shader = shader.replace('kernel ', '').replace('device ', '').replace('constant ', 'const ')
        tables = added_source('NxNativeHalfCodes.h').replace('#pragma once', '')
        with tempfile.TemporaryDirectory() as tmp:
            src, exe = Path(tmp) / 'test.cpp', Path(tmp) / 'native-present.exe'
            src.write_text(PRELUDE + tables + wire + shader + MAIN, encoding='utf-8')
            subprocess.run([cxx, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                            str(src), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    unittest.main()
