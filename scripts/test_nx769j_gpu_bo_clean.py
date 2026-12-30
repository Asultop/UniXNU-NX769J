"""Drive Method 2 with the real staged span walker and a checked cache-line trace."""
import io
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / 'scripts'
PREP = runpy.run_path(str(HERE/'test_nx769j_gpu_prepared_runs.py'))
CPU = runpy.run_path(str(HERE/'test_nx769j_gpu_cache_ranges.py'))
CC = os.environ.get('CXX') or shutil.which('clang++') or shutil.which('g++')

SEGMENT = r'''
        assert(fixture.prepared>fixture.completed && (offset%4096)==0 && offset<bytes);
        ++fixture.segment_calls;
        const size_t i=offset/4096;
        *length=4096;
        if(i==irregular) *length+=3;
        if(i==runStart) *length=8192;
        return pages.at(i);
'''

HOST = r'''
#include "NativeAdrenoMemory.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <cstdint>
#include <cstdlib>
#include <vector>
using vm_offset_t=uintptr_t;
using vm_size_t=uintptr_t;
static constexpr size_t page=4096, total82=82ull<<20, count82=total82/page;
static constexpr uint64_t alias=UINT64_C(1)<<37;
static unsigned selection,shift=4;
#if NX769J_GPU_BO_PREFIX
static bool presenter=true;
static unsigned prefixCalls;
extern "C" bool nx769j_is_current_presenter(void) { return presenter; }
extern "C" IOReturn nx769j_bo_prepare_prefix_path(IOBufferMemoryDescriptor *d,uint8_t *path) {
    assert(presenter && selection==1 && d->getLength()==total82 && !*path);
    ++prefixCalls;
    *path=2;
    return d->prepare();
}
#endif
static size_t failAt;
static bool transient;
static constexpr unsigned emitted(bool staged,bool taken,bool exact,bool batch,unsigned status,bool contig
#if NX769J_GPU_BO_PREFIX
                                 ,unsigned wirePath=0
#endif
                                 ) {
    struct {bool contiguous;} request{contig};
    return @FLAGS@;
}
static_assert((14u|emitted(true,true,true,true,0,false))==190u);
#if NX769J_GPU_BO_PREFIX
static_assert((14u|emitted(true,true,true,true,0,false,2))==1214u);
#endif
static_assert((14u|emitted(true,true,true,false,0,false))==62u);
static_assert((10u|emitted(true,true,false,false,0,false))==26u);
static_assert(!(emitted(true,false,true,true,0,false)&128u));
static_assert(!(emitted(true,true,true,true,1,false)&128u));
struct Trace {
    bool pinned;
    unsigned localDsb;
    size_t passes,dsb,lookups,completed,maintained,lines,start;
};
static Trace trace;
static void disable_preemption() {
    assert(!trace.pinned);
    trace.pinned=true;
    trace.localDsb=0;
    trace.start=trace.lines;
    ++trace.passes;
}
static void enable_preemption() {
    assert(trace.pinned && trace.localDsb==2);
    assert((trace.lines-trace.start)*(4u<<shift)<=64*page);
    trace.pinned=false;
}
static void barrier() {
    assert(trace.pinned && ++trace.localDsb<=2);
    ++trace.dsb;
}
static uint64_t readCtr() {assert(trace.pinned);return uint64_t(shift)<<16;}
static vm_offset_t phystokv(uint64_t pa) {
    assert(trace.pinned && trace.localDsb==1);
    assert(pa==pages.at((trace.lines*(4u<<shift))/page));
    if(++trace.lookups==failAt){
        if(transient) failAt=0;
        return 0;
    }
    return alias+pa;
}
static vm_offset_t phystokv_range(uint64_t pa,vm_size_t *bytes) {
    assert(runStart!=SIZE_MAX && *bytes==8192);
    return phystokv(pa);
}
static void visit(unsigned op,uintptr_t address) {
    assert(trace.pinned && trace.localDsb==1 && op==NativeAdrenoClean);
    const uint64_t logical=trace.lines*(4u<<shift);
    assert(address==alias+pages.at(logical/page)+logical%page);
    ++trace.lines;
}
static void noteMaintenance(uint64_t,size_t bytes) {
    assert(!trace.pinned);
    ++trace.completed;
    trace.maintained+=bytes;
}
@WALKER@
extern "C" boolean_t PE_parse_boot_argn(const char *name,void *out,int bytes) {
    if(strcmp(name,"nx-bo-walk")) return false;
    assert(bytes==sizeof(unsigned));
    *static_cast<unsigned *>(out)=selection;
    return true;
}
extern "C" bool nx769j_gc_lease_pa(void*,uint64_t,uint64_t,uint64_t*) {return false;}
extern "C" bool nx769j_gc_pa_active(uint64_t) {return false;}
IOReturn NativeAdrenoQueryCpu4K(NativeAdrenoCpuState *out) {*out={};return 0;}
IOReturn NativeAdrenoSetPagesCacheMode(const NativeAdrenoPhysicalSpan*,size_t,bool) {return 0;}
IOReturn NativeAdrenoMaintainOwnedPages(void*,size_t,NativeAdrenoCacheOperation) {return 0;}

enum Case { Exact, Small, Split, Long, BadFirst, BadLast, Retry, Mismatch, BadWidth, Discard, Untaken,
            MetadataFailure, WrongOwner, MissingBits, OutsideWidth, WC };
static unsigned cases;
static void exercise(Case mode,size_t n) {
    fixture=MemoryFixture{};
    trace={};
    irregular=runStart=SIZE_MAX;
    pages.clear();
    for(size_t i=0;i<n;++i)pages.push_back(0x20000000ull+2*i*page);
    if(mode==Split) pages[n-1]=pages[n-2]+page;
    if(mode==Long) {runStart=n-2; pages[n-1]=pages[n-2]+page;}
    if(mode==OutsideWidth) pages[n-1]=UINT64_C(1)<<32;
    const bool wc=mode==WC;
    if(mode==Small)irregular=n/2;
    failAt=mode==BadFirst?1:mode==BadLast?n:mode==Retry?65:0;
    transient=mode==Retry;
    fixture.metadata_fail=mode==MetadataFailure;
    const bool cleanFailed=failAt!=0;
    const bool batch=selection==1 && n>=64 && mode!=Split && mode!=Long && mode!=Small &&
                     mode!=MetadataFailure && mode!=MissingBits && mode!=OutsideWidth && !wc;
    NativeAdrenoMemory bo;
    NativeAdrenoSystemPages prep{},freed{};
    prep.cleanBits=mode==MissingBits?0:32;
    const size_t bytes=n*page;
#if NX769J_GPU_BO_PREFIX
    const auto beforePrefix=prefixCalls;
#endif
    assert(!NativeAdrenoMemory::prepareSystem(bytes,wc,&prep));
#if NX769J_GPU_BO_PREFIX
    const bool prefix=presenter && n==count82 && !wc && selection==1;
    assert(prep.wirePath==(prefix?2u:0u));
    assert(prefixCalls==beforePrefix+unsigned(prefix));
#endif
    assert((!wc && !cleanFailed)==prep.cleaned);
    assert(prep.batchCleaned==(batch && !cleanFailed));
    assert(!trace.pinned && trace.dsb==trace.passes*2 && fixture.completed==0);
    assert(fixture.metadata.size()==unsigned(selection==1 && n>=64 && !wc && mode!=MetadataFailure));
    auto *descriptor=prep.descriptor;
    if(!cleanFailed) {
        const size_t runs=wc?0:n-(mode==Long);
        assert(trace.passes==(batch?(n+63)/64:runs));
        assert(trace.lines*(4u<<shift)==(wc?0:bytes));
        assert(trace.maintained==(wc?0:bytes));
        assert(trace.completed==(wc?0:batch?1:runs));
        assert(fixture.segment_calls==runs);
    } else {
        assert(!prep.count && !prep.batchCleaned);
        assert(trace.lines*(4u<<shift)==(trace.lookups-1)*page);
        if(batch) assert(!trace.completed && !trace.maintained);
    }
    const auto prior=fixture.segment_calls;
    if(mode==Exact && n==count82)
        printf("mode=%u bytes=%zu queries=%u lines=%zu windows=%zu dsb=%zu calls=%zu\n",
               selection,bytes,prior,trace.lines,trace.passes,trace.dsb,trace.completed);
    trace={};
    if(mode==BadLast)failAt=n;
    if(mode==Discard) {
        NativeAdrenoMemory::discardSystem(&prep);
    } else if(mode==BadWidth || mode==WrongOwner || mode==Untaken) {
        assert(batch);
        if(mode==WrongOwner)prep.spanOwner=nullptr;
        const int rc=bo.allocateSystem(bytes,mode==BadWidth?36:32,mode==Untaken?bytes-1:bytes,false,&prep);
        assert(rc!=0 && prep.descriptor==descriptor && prep.spans && !bo.spanCount());
        assert(!fixture.completed && !trace.passes && fixture.segment_calls==prior);
        NativeAdrenoMemory::discardSystem(&prep);
    } else {
        if(mode==Mismatch) fixture.wrong_length=true;
        auto status=bo.allocateSystem(bytes,32,bytes,wc,&prep);
        assert(!prep.descriptor && !prep.spans && !prep.batchCleaned);
        if(mode==BadFirst || mode==BadLast || mode==Mismatch || mode==MetadataFailure || mode==OutsideWidth) {
            assert(status!=0 && !bo.spanCount());
            if(mode==BadFirst || mode==BadLast) {
                assert(trace.lines*(4u<<shift)==(mode==BadFirst?0:bytes-page));
                assert(!trace.pinned && trace.dsb==2*trace.passes && !trace.completed);
            }
        } else {
            assert(!status && fixture.created==1 && fixture.prepared==1 && !fixture.completed);
            if(mode==Retry) {
                assert(trace.maintained==bytes && trace.dsb==2*trace.passes && trace.completed==1);
                assert(fixture.segment_calls==prior+n);
            } else if(batch) assert(fixture.segment_calls==prior && !trace.passes);
            auto *contents=static_cast<const unsigned char *>(descriptor->raw);
            for(size_t i=0;i<bytes;++i)assert(contents[i]==0);
            auto first=bo.spans()[0];
            assert(NativeAdrenoMemory::ownsAnyPage(&first,1));
            assert(!bo.holdForDevice() && bo.releaseSystemInto(&freed)==kIOReturnBusy);
            assert(!freed.descriptor && !fixture.completed);
            assert(!bo.retireAfterQuiescence() && !bo.releaseSystemInto(&freed));
            assert(!NativeAdrenoMemory::ownsAnyPage(&first,1));
            assert(freed.descriptor==descriptor && !fixture.completed);
            NativeAdrenoMemory::discardSystem(&freed);
        }
    }
    assert(!bo.release() && !trace.pinned && fixture.completed==1 && fixture.released==1);
    assert(fixture.live.empty() && fixture.metadata.empty());
    ++cases;
}
int main(int argc,char **argv) {
    assert(argc==2);
    selection=std::atoi(argv[1]);
    exercise(Exact,count82);
#if NX769J_GPU_BO_PREFIX
    presenter=false;
    exercise(Exact,count82);
    presenter=true;
    exercise(WC,count82);
#endif
    for(Case m:{BadFirst,BadLast}) exercise(m,count82);
    for(unsigned s:{3u,4u,5u}) {
        shift=s;
        for(size_t n:{63u,64u,65u,127u,128u,129u}) exercise(Exact,n);
        for(Case m:{Small,Split,Long,Retry,Mismatch,Discard,MetadataFailure,MissingBits,OutsideWidth,WC})
            exercise(m,129);
        if(selection==1)for(Case m:{BadWidth,WrongOwner,Untaken})exercise(m,129);
    }
    printf("passed %u\n",cases);
}
'''

@unittest.skipUnless(CC, 'requires a C++17 compiler')
class BatchClean(unittest.TestCase):
    def test_same_lines_preemption_and_failure(self):
        self.run_case(False)

    def test_prefix_does_not_change_cache_or_lifetime(self):
        self.run_case(True)

    def run_case(self, prefix):
        tree = Path(os.environ.get('NX769J_GPU_TREE', ROOT.parent/'UniXNU'))
        repo = (tree/'components.toml').resolve().parent/'drivers/Adreno740'
        if not repo.is_dir() and not os.environ.get('NX769J_GPU_TREE'):
            self.skipTest('set NX769J_GPU_TREE to the resolved driver tree')
        pin = json.loads((HERE/'data/nx769j-adreno-inputs.json').read_text())['historical_r272']['adreno740_revision']
        snapshot = subprocess.check_output(['git', '-C', repo, 'archive', '--format=tar', pin])
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            src = work/'adreno'
            with tarfile.open(fileobj=io.BytesIO(snapshot)) as files:
                files.extractall(src, filter='data')
            with patch.dict(os.environ, **PREP['TARGET'], NX769J_GPU_BO_PREFIX=str(int(prefix)),
                            XNU_RESIDENT_DRIVERS='1', NX769J_GPU_CACHE_RANGES='1',
                            NX769J_RESIDENT_DIRECT='1', NX769J_ORDERLY_EDL='1',
                            NX769J_METAL_PROFILE='r272', NX769J_GPU_PREPARED_RUNS='0'):
                PREP['builder'](work)['patch_historical_adreno'](src, False, True, True, True, True)
            for name in ('IOKit/IOTypes.h', 'IOKit/IOBufferMemoryDescriptor.h', 'IOKit/IOLib.h', 'kern/task.h'):
                (src/name).parent.mkdir(exist_ok=True)
                (src/name).touch()
            fixture = src/'tests/XnuMemoryFixture.h'
            data = fixture.read_text()
            start = data.index('++fixture.segment_calls;')
            end = data.index('\n    }', start)
            data = data[:start] + SEGMENT + data[end:]
            data = data.replace('inline MemoryFixture fixture;', '''inline MemoryFixture fixture;
#include <cassert>
#include <cstdio>
inline std::vector<uint64_t> pages;
inline size_t irregular,runStart;''')
            fixture.write_text(data)
            body = CPU['instrument']((src/'NativeAdrenoCpu.cpp').read_text())
            publish = (src/'NativeAdrenoPublish.cpp').read_text()
            flags = publish.split('nx769j_methods::boTrace(trace,done,walkQueries,', 1)[1].split(');', 1)[0]
            self.assertIn('batch=pages.batchCleaned', publish)
            self.assertIn('pages.cleanBits=connection->core_->boOutputBits()', publish)
            (src/'batch.cpp').write_text(HOST.replace('@WALKER@', body).replace('@FLAGS@', flags))
            exe = src/'batch'
            subprocess.run([CC, '-std=c++17', '-O2', *shlex.split(os.getenv('CXXFLAGS', '')),
                            '-UNDEBUG', '-I.', '-include', str(fixture), '-DNX769J_RESIDENT_IO=1',
                            '-DNX769J_GPU_WAIT_RESULTS=1', *(['-DNX769J_GPU_BO_PREFIX=1'] if prefix else []),
                            'NativeAdrenoMemory.cpp',
                            'tests/HostKernelHooks.cpp', 'batch.cpp', '-o', str(exe)],
                           cwd=src, check=True, timeout=80)
            for mode in (0, 1, 2):
                with self.subTest(mode=mode):
                    output = subprocess.check_output([exe, str(mode)], text=True, timeout=35)
                    print(output.strip())
                    self.assertIn('bytes=85983232 queries=20992 lines=1343488', output)
                    if mode == 1:
                        self.assertIn('windows=328 dsb=656 calls=1', output)
                        self.assertIn('passed 62' if prefix else 'passed 60', output)
                    else:
                        self.assertIn('windows=20992 dsb=41984 calls=20992', output)
                        self.assertIn('passed 53' if prefix else 'passed 51', output)


if __name__ == '__main__':
    unittest.main()
