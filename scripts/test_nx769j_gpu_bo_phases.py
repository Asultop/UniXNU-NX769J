"""Replay the Method 2 wire, ownership and telemetry changes on the pinned driver."""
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

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / 'scripts'
PREP = runpy.run_path(str(HERE / 'test_nx769j_gpu_prepared_runs.py'))
METHODS = runpy.run_path(str(HERE / 'test_nx769j_gpu_methods.py'))
GPU = ROOT / 'package/gpu'
CC = os.environ.get('CXX') or shutil.which('clang++') or shutil.which('g++')

# Mirror the native 4K descriptor's per-UPL run lengths. Keep every cache
# call in order so the same inputs can be compared across boot switches.
HOST = r'''
#include "NativeAdrenoMemory.h"
#include <cassert>
#include <cstring>
#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <vector>
static unsigned selection;
extern "C" boolean_t PE_parse_boot_argn(const char *name,void *out,int size) {
    if(std::strcmp(name,"nx-bo-walk") || selection==99) return false;
    assert(size==sizeof(unsigned));
    *static_cast<unsigned *>(out)=selection;
    return true;
}
extern "C" bool nx769j_gc_lease_pa(void*,uint64_t,uint64_t,uint64_t*) {return false;}
extern "C" bool nx769j_gc_pa_active(uint64_t) {return false;}
IOReturn NativeAdrenoQueryCpu4K(NativeAdrenoCpuState *out) {*out={};return fixture.cpu_status;}
IOReturn NativeAdrenoSetPagesCacheMode(const NativeAdrenoPhysicalSpan*,size_t,bool) {return 0;}
IOReturn NativeAdrenoMaintainOwnedPages(void*,size_t,NativeAdrenoCacheOperation) {return 0;}
static uint64_t fingerprint,cleanBytes;
static unsigned cleanCalls,reclean,failClean;
IOReturn NativeAdrenoMaintainPhysicalPages(uint64_t pa,size_t bytes,NativeAdrenoCacheOperation op) {
    assert(bytes && !(bytes%4096) && op==NativeAdrenoClean);
    ++cleanCalls;
    fingerprint=(fingerprint*65537u+pa)*31u+bytes;
    if(cleanCalls==failClean) return kIOReturnIOError;
    cleanBytes+=bytes;
    return 0;
}
IOReturn NativeAdrenoMaintainSpans(const NativeAdrenoPhysicalSpan*,size_t,size_t,size_t bytes,
                                   NativeAdrenoCacheOperation op) {
    assert(op==NativeAdrenoClean);
    ++reclean;
    cleanBytes+=bytes;
    return 0;
}

enum Mode { Normal, WC, ShortLength, LongLength, Fragment, InvalidPA, HighPA, EndPA, CrossPA,
            CleanFailure, MetadataFailure, LostOwner, DamagedOffset, DamagedLength, DamagedPA,
            Incomplete, ChangedWidth, ChangedSize, ChangedCache, BadLength, Discard, Deferred, Exposed };

static constexpr uint64_t width=UINT64_C(1)<<32;
static unsigned cases;
static void exercise(unsigned count,unsigned run,unsigned split,Mode mode=Normal) {
    fixture=MemoryFixture{};
    pages.clear();
    failClean=cleanCalls=reclean=metadataAttempts=0;
    cleanBytes=0;
    cut=split;
    shortAt=0;
    extra=mode==LongLength?count*4096u:mode==Fragment?7:0;
    for(unsigned i=0;i<count;++i)
        pages.push_back(0x20000000ull+4096ull*(i+i/run));
    if(mode==ShortLength) {cut=1;shortAt=count/2+1;}
    if(mode==InvalidPA) pages[count/2]=0;
    if(mode==HighPA) pages[count/2]=width;
    if(mode==EndPA || mode==CrossPA)
        for(unsigned i=0;i<count;++i) pages[i]=width-count*4096ull+i*4096ull+(mode==CrossPA?4096:0);
    if(mode==CleanFailure) {failClean=2;cut=1;}
    fixture.metadata_fail=mode==MetadataFailure;
    const size_t bytes=count*4096ull;
    NativeAdrenoSystemPages prep{},freed{};
    NativeAdrenoMemory mem;
    const bool wc=mode==WC;
    assert(!NativeAdrenoMemory::prepareSystem(bytes,wc,&prep));
    const unsigned before=fixture.segment_calls;
    const bool fast=selection==1 && count>=64 && !wc;
    assert(before==prep.queries && metadataAttempts==unsigned(fast));
    assert(prep.capacity==(fast?count:0) && prep.spanOwner==(fast?prep.descriptor:nullptr));
    assert(fixture.created==1 && fixture.prepared==1 && !fixture.completed);
    auto *desc=prep.descriptor;
    auto *original=prep.spans;
    if(mode==Discard) {
        NativeAdrenoMemory::discardSystem(&prep);
    } else if(mode==LostOwner) {
        assert(fast);
        prep.spanOwner=nullptr;
        assert(mem.allocateSystem(bytes,32,bytes,false,&prep)==kIOReturnBadArgument);
        assert(prep.descriptor==desc && !mem.spanCount());
        NativeAdrenoMemory::discardSystem(&prep);
    } else if(mode==ChangedWidth || mode==ChangedSize || mode==ChangedCache) {
        assert(fast);
        const auto requested=mode==ChangedSize ? bytes-4096 : bytes;
        assert(mem.allocateSystem(requested,mode==ChangedWidth?31:32,bytes,
                                  mode==ChangedCache,&prep)==kIOReturnBadArgument);
        assert(prep.descriptor==desc && !mem.spanCount());
        assert(metadataAttempts==1 && fixture.created==1 && fixture.segment_calls==before);
        NativeAdrenoMemory::discardSystem(&prep);
    } else {
        if(mode==DamagedOffset) ++prep.spans[0].offset;
        if(mode==DamagedLength) prep.spans[0].bytes=bytes+4096;
        if(mode==DamagedPA) prep.spans[0].physical=width;
        if(mode==Incomplete) --prep.count;
        if(mode==BadLength) fixture.wrong_length=true;
        const int status=mem.allocateSystem(bytes,32,bytes,wc,&prep);
        assert(!prep.descriptor && !prep.spans && !prep.capacity && !prep.count);
        const unsigned lockQueries=fixture.segment_calls-before;
        const bool anomaly=mode==LongLength || mode==Fragment || mode==CleanFailure;
        if(mode==MetadataFailure) assert(status==kIOReturnNoMemory && !lockQueries);
        else if(mode==ShortLength || mode==InvalidPA || mode==HighPA || mode==CrossPA ||
                mode==BadLength || (mode>=DamagedOffset && mode<=Incomplete)) {
            assert(status==kIOReturnUnsupported);
        } else {
            assert(status==0 && mem.spanCount() && fixture.prepared==1 && !fixture.completed);
            assert(lockQueries==(fast && !anomaly ? 0u : count));
            if(fast) assert(mem.spans()==original);
            assert(reclean==unsigned(mode==CleanFailure));
            assert(cleanBytes==(wc?0:bytes+(mode==CleanFailure?4096:0)));
            auto *zero=static_cast<const unsigned char *>(desc->raw);
            for(size_t i=0;i<bytes;++i) assert(!zero[i]);
            size_t pos=0;
            for(size_t i=0;i<mem.spanCount();++i) {
                auto s=mem.spans()[i];
                assert(s.offset==pos && s.bytes && !(s.bytes%4096));
                for(size_t k=0;k<s.bytes;k+=4096) assert(s.physical+k==pages.at((pos+k)/4096));
                pos+=s.bytes;
            }
            assert(pos==bytes);
            const auto first=mem.spans()[0];
            assert(NativeAdrenoMemory::ownsAnyPage(&first,1));
            assert(!mem.holdForDevice());
            assert(mem.release()==kIOReturnBusy && mem.releaseSystemInto(&freed)==kIOReturnBusy);
            assert(!freed.descriptor && !fixture.completed && NativeAdrenoMemory::ownsAnyPage(&first,1));
            assert(!mem.retireAfterQuiescence());
            if(mode==Exposed) desc->retain();
            if(mode==Deferred || mode==Exposed) {
                assert(!mem.releaseSystemInto(&freed));
                assert(!freed.spans && freed.descriptor==desc && !fixture.completed);
                NativeAdrenoMemory::discardSystem(&freed);
                if(mode==Exposed) {
                    assert(desc->retains==1 && !fixture.released);
                    desc->release();
                }
            } else assert(!mem.release());
            assert(!NativeAdrenoMemory::ownsAnyPage(&first,1));
            if(count==8192 && !split && mode==Normal)
                std::printf("32MiB run=%u prepare=%u locked=%u clean=%u bytes=%llu\n",
                            run,before,lockQueries,cleanCalls,(unsigned long long)cleanBytes);
        }
        // A descriptor whose length changes after preparation is rejected
        // before the original locked walk would have allocated its table.
        assert(metadataAttempts==unsigned(fast || mode!=BadLength));
    }
    assert(!mem.release() && fixture.metadata.empty() && !prep.spans && !prep.descriptor);
    assert(fixture.live.empty() && fixture.prepared==1 && fixture.completed==1 && fixture.released==1);
    ++cases;
}

int main(int argc,char **argv) {
    assert(argc==2);
    selection=std::atoi(argv[1]);
    assert(nx769j_bo_walk_mode()==(selection<=2?selection:0));
    for(unsigned n:{1u,63u,64u,257u,1024u}) for(unsigned run:{1u,2u,7u,128u,2048u})
        for(unsigned split:{0u,1u,3u,17u}) exercise(n,run,split);
    for(unsigned run:{1u,64u,8192u}) exercise(8192,run,0);
    for(Mode m:{WC,ShortLength,LongLength,Fragment,InvalidPA,HighPA,EndPA,CrossPA,CleanFailure,
                MetadataFailure,BadLength,Discard,Deferred,Exposed}) exercise(128,8,0,m);
    std::printf("cache trace %llu\n",(unsigned long long)fingerprint);
    if(selection==1) for(Mode m:{LostOwner,DamagedOffset,DamagedLength,DamagedPA,Incomplete,
                                  ChangedWidth,ChangedSize,ChangedCache})
        exercise(128,8,0,m);
    std::printf("passed %u\n",cases);
}
'''

EVENT = r'''
int main() {
    now=1000000000; gesture=339004; busy=true;
    assert(!nx769j_methods::boActive());
    nx769j_gpu_methods_tick(false);
    assert(!nx769j_methods::boActive());
    selection=2;
    assert(nx769j_methods::boActive());
    NativeAdrenoBoTrace t{now+500000,32768,14,10,20,30,40,50,60,70,128,0,0};
    inside=true;
    pid=10;
    nx769j_methods::boTrace(t,t.entered+99999000,128,0);
    pid=61;
    nx769j_methods::boTrace(t,t.entered-1,128,0);
    nx769j_methods::boTrace(t,t.entered+280000,128,48);
    t.kib=4096;
    nx769j_methods::boTrace(t,t.entered+80000,128,0);
    assert(rows.empty());
    inside=false;
    now+=100000000;
    gesture=339006; nx769j_gpu_methods_tick(false);
    assert(rows.back()=="NX769J BO id=339004 us=1000500 kib=32768 dt=280 t=10/20/30/40/50/60/70 "
                        "sp=128 q=128 fl=62 rc=0 n=1/2\n");
    rows.clear();
    nx769j_methods::boTrace(t,t.entered+100000000,128,0); // straddled the window
    busy=false;
    nx769j_gpu_methods_tick(false);
    for(auto &s:rows)assert(s.find("NX769J BO ")==std::string::npos);
}
'''


@unittest.skipUnless(CC, 'requires C++17')
class BoPhases(unittest.TestCase):
    @staticmethod
    def compile(src, exe, command):
        subprocess.run([CC, '-std=c++17', '-O2', *shlex.split(os.getenv('CXXFLAGS', '')),
                        '-UNDEBUG', *command, '-o', str(exe)], cwd=src, check=True, timeout=80)

    def test_peak_selection_after_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)
            exe = src/'bo_events'
            text = METHODS['HOST'].split('static void dispatch(')[0]
            header = '''#define NX769J_BO_PHASES 1
static uint32_t selection;
static uint32_t nx769j_bo_walk_mode() {return selection;}
struct NativeAdrenoBoTrace {uint64_t entered;
    uint32_t kib,flags,limit_us,create_us,wire_us,clean_us,lock_us,dispatch_us,discard_us,spans;
    int32_t status;uint32_t reserved;};
'''
            text = text.replace('#define printf capture', header + '#define printf capture')
            (src/'events.cpp').write_text(text + EVENT)
            self.compile(src, exe, ['-I', str(GPU), 'events.cpp'])
            subprocess.run([exe], check=True, timeout=15)

    def test_pinned_adoption_and_lifecycle(self):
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
            PREP['builder'](work)['patch_historical_adreno'](src, False, True, True, True, True)
            publish = (src/'NativeAdrenoPublish.cpp').read_text()
            start = publish.index('const bool alloc=method==NativeAdrenoMethodBoAlloc')
            self.assertLess(publish.index('unlockTimed(lockWait);', publish.index('dispatched=', start+250)),
                            publish.index('if(sample)nx769j_methods::boTrace', start))
            for name in ('IOKit/IOTypes.h', 'IOKit/IOBufferMemoryDescriptor.h', 'IOKit/IOLib.h', 'kern/task.h'):
                (src/name).parent.mkdir(exist_ok=True)
                (src/name).touch()
            fixture = src/'tests/XnuMemoryFixture.h'
            data = fixture.read_text()
            start = data.index('++fixture.segment_calls;')
            end = data.index('\n    }', start)
            data = data[:start] + PREP['SEGMENT'] + data[end:]
            data = data.replace('inline MemoryFixture fixture;', '''inline MemoryFixture fixture;
#include <cassert>
#include <cstdio>
inline unsigned metadataAttempts;
inline std::vector<uint64_t> pages;
inline size_t cut, shortAt, extra;''')
            data = data.replace('if(fixture.metadata_fail)', '++metadataAttempts; if(fixture.metadata_fail)')
            fixture.write_text(data)
            (src/'walk.cpp').write_text(HOST)
            exe = src/'walk'
            self.compile(src, exe, ['-I.', '-include', str(fixture), '-DNX769J_RESIDENT_IO=1',
                                   '-DNX769J_GPU_WAIT_RESULTS=1', 'NativeAdrenoMemory.cpp',
                                   'tests/HostKernelHooks.cpp', 'walk.cpp'])
            traces = set()
            for selection in (99, 0, 1, 2, 3):
                with self.subTest(selection=selection):
                    log = subprocess.check_output([exe, str(selection)], text=True, timeout=35)
                    self.assertIn('passed 125' if selection == 1 else 'passed 117', log)
                    calls = 0 if selection == 1 else 8192
                    for run in (1, 64, 8192):
                        n = 8192 // run
                        self.assertIn(f'32MiB run={run} prepare={n} locked={calls} clean={n} bytes=33554432', log)
                    traces.add(next(line for line in log.splitlines() if line.startswith('cache trace ')))
            self.assertEqual(len(traces), 1)


if __name__ == '__main__':
    unittest.main()
