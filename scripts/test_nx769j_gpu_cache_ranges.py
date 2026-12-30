"""Compare the board's maintenance walks with the target XNU aperture functions."""
import io
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / 'scripts/build-nx769j-gpu.py'
FLAG = 'NX769J_GPU_CACHE_RANGES'
TARGET = dict(UNIXNU_DEVICE=str(ROOT), XNU_RESIDENT_IO='1', UNIXNU_IPSW_BUILD='24A446')


def builder():
    fake = SimpleNamespace(IOS_VERSION='27.0', TRIPLE='test', check_object=None)
    with patch.dict(os.environ, TARGET), patch.object(sys, 'path', sys.path[:]), \
            patch.dict(sys.modules, kernel_target=fake):
        return runpy.run_path(str(BUILDER))


def instrument(source):
    start = source.index('IOReturn NativeAdrenoMaintainSpans(')
    body = source[start:source.index('/* A user BO', start)]
    body = re.sub(r'__asm__ volatile\("mrs .*?;', 'ctr=readCtr();', body)
    body = body.replace('__asm__ volatile("dsb sy":::"memory");', 'barrier();')
    for i, op in enumerate(('cvac', 'civac', 'ivac')):
        body = body.replace('__asm__ volatile("dc ' + op + ', %0"::"r"(address):"memory");',
                            f'visit({i},address);')
    if '__asm__' in body:
        raise ValueError('unexpected cache instruction')
    return body


HARNESS = r'''
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <random>
#include <vector>
#define NX769J_RESIDENT_IO 1
using vm_offset_t=uintptr_t;
using vm_map_address_t=uint64_t;
using vm_size_t=uintptr_t;
using pmap_paddr_t=uint64_t;
using IOReturn=int;
enum {kIOReturnSuccess=0,kIOReturnBadArgument=1,kIOReturnUnsupported=2};
enum NativeAdrenoCacheOperation {NativeAdrenoClean,NativeAdrenoCleanInvalidate,NativeAdrenoInvalidate};
struct NativeAdrenoPhysicalSpan {uint64_t offset,physical,bytes;};
using Span=NativeAdrenoPhysicalSpan;
constexpr uint64_t P=4096, PAGE_SIZE=P, PAGE_MASK=P-1, gPhysBase=1ull<<32;
constexpr uint64_t gPhysSize=16384*P, real_phys_size=gPhysSize, gVirtBase=5ull<<32;
constexpr unsigned PTOV_TABLE_SIZE=8;
struct Region {uint64_t pa,va,len;};
static Region ptov_table[PTOV_TABLE_SIZE];
namespace xnu {
#define __improbable(x) (x)
#define panic(...) std::abort()
@XNU@
#undef panic
#undef __improbable
}
struct Trace {
    std::vector<uint64_t> events;
    unsigned batches=0, barriers=0, lookups=0, ranges=0, lines=0;
    bool pinned=false;
};
static Trace *logp;
static unsigned ctrShift=4, inject=0;
static uint64_t mach_absolute_time() {return 42;}
static uint64_t readCtr() {assert(logp->pinned);return uint64_t(ctrShift)<<16;}
static void disable_preemption() {
    assert(!logp->pinned);logp->pinned=true;++logp->batches;
    logp->lines=0;logp->events.push_back(1);
}
static void enable_preemption() {
    assert(logp->pinned && !(logp->barriers&1));
    logp->pinned=false;logp->events.push_back(2);
}
static void barrier() {assert(logp->pinned);++logp->barriers;logp->events.push_back(3);}
static void noteMaintenance(uint64_t t,size_t bytes) {
    assert(t==42 && !logp->pinned);logp->events.push_back(4);logp->events.push_back(bytes);
}
static void visit(unsigned op,uintptr_t address) {
    assert(logp->pinned && (logp->barriers&1) && !(address&3));
    assert(++logp->lines*(4ull<<ctrShift)<=64*P);
    logp->events.push_back(address|op);
}
static vm_offset_t phystokv(uint64_t pa) {
    assert(logp->pinned && pa>=gPhysBase && pa-gPhysBase<gPhysSize);
    ++logp->lookups;
    return xnu::phystokv(pa);
}
static vm_map_address_t phystokv_range(uint64_t pa,vm_size_t *length) {
    assert(logp->pinned && !(pa&PAGE_MASK) && pa>=gPhysBase && pa-gPhysBase<gPhysSize);
    assert(*length>P && *length<=64*P && !(*length&PAGE_MASK) && *length<=gPhysSize-(pa-gPhysBase));
    ++logp->lookups;++logp->ranges;
    if(inject==1)*length=0;
    if(inject==2)*length=P+1;
    if(inject==3)*length+=P;
    if(inject==4)return UINTPTR_MAX-P+1;
    if(inject==5)return 0;
    if(inject==6)return gVirtBase+1;
    return xnu::phystokv_range(pa,length);
}
namespace baseline {
@BASE@
}
namespace candidate {
@TRIAL@
}
static unsigned cases;
static void compare(const std::vector<Span> &spans, size_t off, size_t bytes,
                    int expected=0, int lookups=-1) {
    for(int i=0;i<3;++i) {
        Trace a,b;
        const auto op=NativeAdrenoCacheOperation(i);
        logp=&a;
        int before=baseline::NativeAdrenoMaintainSpans(spans.data(),spans.size(),off,bytes,op);
        logp=&b;
        int after=candidate::NativeAdrenoMaintainSpans(spans.data(),spans.size(),off,bytes,op);
        assert(before==expected && after==before && !a.pinned && !b.pinned);
        assert(a.events==b.events && a.batches==b.batches && a.barriers==b.barriers);
        assert(b.lookups<=a.lookups);
        if(lookups>=0 && b.lookups!=unsigned(lookups)) {
            std::fprintf(stderr,"case %u expected %d lookups, got %u\n",cases,lookups,b.lookups);
            std::abort();
        }
        if(!after)assert(b.batches==(bytes+64*P-1)/(64*P) && b.barriers==2*b.batches);
        ++cases;
    }
}
int main() {
    // Exact native XNU fallback when a PA is absent from ptov_table.
    const uint64_t B=gPhysBase;
    vm_size_t available=64*P;
    assert(xnu::phystokv_range(B,&available)==gVirtBase && available==P);
    compare({{0,B,129*P}},0,129*P,0,129);
    ptov_table[0]={B,9ull<<32,gPhysSize};
    compare({{0,B,5425*P}},0,5425*P,0,85);
    compare({{0,B,66*P}},P,64*P,0,1);
    std::vector<Span> fragmented;
    for(unsigned i=0;i<129;++i)fragmented.push_back({P*i,B+P*(512-2*i),P});
    compare(fragmented,0,129*P,0,129);
    compare({{0,B-P,66*P}},0,66*P,0,2);
    compare({{0,B+gPhysSize-3*P,65*P}},0,65*P,0,1);
    compare({{0,B-128*P,128*P}},0,128*P,0,0);
    // Reversed aperture order, an uncovered page, and a partial final run.
    ptov_table[0]={B,15ull<<32,4*P};
    ptov_table[1]={B+5*P,7ull<<32,123*P};
    compare({{0,B,128*P}},0,128*P,0,4);
    compare({{0,B,128*P}},2*P,61*P,0,3);
    compare({{0,B,3*P},{3*P,B+20*P,66*P}},P,68*P,0,3);
    // 2 pages in window 1, 48 in window 2, then 18 native one-page fallbacks.
    compare({{0,B,3*P},{3*P,B+80*P,66*P}},P,68*P,0,20);
    compare({{0,B,4*P},{5*P,B+5*P,P}},P,5*P,1);
    compare({{0,B,4*P}},P,4*P,1);
    compare({{0,B,4*P}},1,P,1);
    compare({{0,B,4*P}},0,0,1);
    compare({{0,B,4*P}},SIZE_MAX-P+1,P,1);
    compare({{0,UINT64_MAX-P+1,2*P}},0,P,1);
    compare({{0,B+1,P}},0,P,1);
    compare({{0,0,P}},0,P,1);
    compare({{0,B,0}},0,P,1);
    compare({},0,P,1);
    for(unsigned v:{0u,2u,4u,5u,10u,11u}) {
        ctrShift=v;
        compare({{0,B,66*P}},0,66*P,v==11?2:0);
    }
    ctrShift=4;
    for(inject=1;inject<=6;++inject) {
        Trace t;logp=&t;
        assert(candidate::NativeAdrenoMaintainPhysicalPages(B,2*P,NativeAdrenoInvalidate)==2);
        assert(t.lookups==1 && !t.lines && t.barriers==2 && !t.pinned);
    }
    inject=0;
    std::mt19937 rng(326);
    for(unsigned test=0;test<384;++test) {
        std::vector<Span> spans;
        size_t total=0;
        for(unsigned k=0;k<5;++k) {
            size_t count=rng()%60+1;
            uint64_t pa=B+(rng()%200)*P;
            if(k==3)pa=B+gPhysSize-(rng()%16)*P;
            spans.push_back({total*P,pa,count*P}); total+=count;
        }
        const size_t first=rng()%total, n=1+rng()%(total-first);
        compare(spans,first*P,n*P);
    }
    std::printf("PASS %u equivalent walks, 6 invalid aperture replies; "
                "5425 contiguous pages: 85 lookups; 129 fragmented: 129; 129 fallback: 129\n",cases);
}
'''


class CacheRanges(unittest.TestCase):
    def test_requires_explicit_resident_opt_in(self):
        with patch.dict(os.environ, TARGET):
            config = builder()['resident_gpu_option']
            os.environ.pop(FLAG, None)
            self.assertFalse(config(FLAG))
            os.environ[FLAG] = '1'
            self.assertTrue(config(FLAG))
            for bad in ({FLAG: 'auto'}, {'XNU_RESIDENT_IO': '0'}, {'UNIXNU_IPSW_BUILD': '20F66'}):
                with self.subTest(bad=bad), patch.dict(os.environ, bad):
                    with self.assertRaisesRegex(ValueError, FLAG):
                        config(FLAG)
            os.environ[FLAG] = '0'
            self.assertFalse(config(FLAG))

    def test_cache_instructions_match_at_aperture_boundaries(self):
        if not os.environ.get('NX769J_GPU_TREE'):
            self.skipTest('set NX769J_GPU_TREE to the resolved 24A446 tree')
        tree = Path(os.environ['NX769J_GPU_TREE'])
        vm = (tree / '.cache/xnu-work/osfmk/arm64/arm_vm_init.c').read_text()
        native = vm[vm.index('vm_map_address_t\nphystokv('):vm.index('vm_offset_t\nml_static_vtop(')]
        source = HARNESS.replace('@XNU@', native)
        repo = (tree / 'components.toml').resolve().parent / 'drivers/Adreno740'
        pin = json.loads((ROOT / 'scripts/data/nx769j-adreno-inputs.json').read_text())['historical_r272']['adreno740_revision']
        archive = subprocess.check_output(['git', '-C', repo, 'archive', '--format=tar', pin])
        build = builder()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, TARGET):
            for enabled, tag in ((False, '@BASE@'), (True, '@TRIAL@')):
                path = Path(tmp)/str(int(enabled))
                with tarfile.open(fileobj=io.BytesIO(archive)) as files:
                    files.extractall(path, filter='data')
                os.environ[FLAG] = str(int(enabled))
                build['patch_historical_adreno'](path, False, build['resident_gpu_option'](FLAG))
                body = instrument((path / 'NativeAdrenoCpu.cpp').read_text())
                self.assertEqual('phystokv_range(' in body, enabled)
                source = source.replace(tag, body)
            src, exe = Path(tmp)/'walk.cpp', Path(tmp)/'walk.exe'
            src.write_text(source)
            cc = os.environ.get('CXX') or shutil.which('clang++') or shutil.which('g++')
            if not cc:
                self.skipTest('host C++ compiler required')
            subprocess.run([cc, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                            *shlex.split(os.getenv('CXXFLAGS', '')), '-UNDEBUG',
                            src, '-o', exe], check=True, timeout=90)
            subprocess.run([exe], check=True, timeout=30)


if __name__ == '__main__':
    unittest.main()
