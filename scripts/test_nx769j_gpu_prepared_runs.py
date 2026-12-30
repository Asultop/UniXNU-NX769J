"""Check selected BO walks on temporary copies of the pinned Adreno740 source."""
import io
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / 'scripts/build-nx769j-gpu.py'
FLAG = 'NX769J_GPU_PREPARED_RUNS'
TARGET = dict(UNIXNU_DEVICE=str(ROOT), XNU_RESIDENT_IO='1', UNIXNU_IPSW_BUILD='24A446')

# Model XNU's kIOMemoryMapperNone contract. A block boundary can split an
# otherwise contiguous physical run. Tests observe the public allocation,
# ownership and release behaviour and count descriptor queries at that seam.
SEGMENT = r'''
        ++fixture.segment_calls;
        const size_t i=offset/4096;
        assert(fixture.prepared>fixture.completed && i<pages.size());
        size_t n=1;
        while(i+n<pages.size() && (!cut || n<cut) && pages[i+n]==pages[i]+4096*n)++n;
        *length=shortAt==i+1 ? 4095 : n*4096+extra;
        return pages[i];
'''

HOST = r'''
#include "NativeAdrenoMemory.h"
#include <random>
extern "C" bool nx769j_gc_lease_pa(void*,uint64_t,uint64_t,uint64_t*) {return false;}
extern "C" bool nx769j_gc_pa_active(uint64_t) {return false;}
IOReturn NativeAdrenoQueryCpu4K(NativeAdrenoCpuState *out) {*out={};return kIOReturnSuccess;}
IOReturn NativeAdrenoSetPagesCacheMode(const NativeAdrenoPhysicalSpan*,size_t,bool) {return kIOReturnSuccess;}
IOReturn NativeAdrenoMaintainOwnedPages(void*,size_t,NativeAdrenoCacheOperation) {return kIOReturnSuccess;}
static size_t cleaned;
IOReturn NativeAdrenoMaintainPhysicalPages(uint64_t,size_t n,NativeAdrenoCacheOperation) {
    cleaned+=n;
    return kIOReturnSuccess;
}
IOReturn NativeAdrenoMaintainSpans(const NativeAdrenoPhysicalSpan*,size_t,size_t,size_t n,NativeAdrenoCacheOperation) {
    cleaned+=n;
    return kIOReturnSuccess;
}

enum Mode { Prepared, Unprepared, WC, Kernel, InvalidPA, Unaligned, TooHigh, CrossesLimit,
            Short, NoMetadata, SplitLength, Overlong, ExactLimit, Discard };
static unsigned cases;
static void exercise(unsigned count,unsigned run,unsigned split,Mode mode=Prepared) {
    fixture=MemoryFixture{};
    cleaned=0;
    pages.clear();
    cut=split;
    extra=mode==SplitLength?3:mode==Overlong?count*4096u:0;
    shortAt=0;
    for(unsigned i=0;i<count;++i)pages.push_back(0x30000000ull+4096ull*(i+i/run));
    const auto limit=1ull<<32;
    if(mode==InvalidPA)pages[count/2]=0;
    if(mode==Unaligned)++pages[count/2];
    if(mode==TooHigh)pages[count/2]=limit;
    if(mode==CrossesLimit || mode==ExactLimit) {
        for(unsigned i=0;i<count;++i)
            pages[i]=limit-4096ull*(mode==ExactLimit?count:count/2)+4096ull*i;
        run=count;
    }
    if(mode==Short) {shortAt=count/2+1;cut=1;}
    fixture.metadata_fail=mode==NoMetadata;
    size_t bytes=count*4096u;
    NativeAdrenoSystemPages prep{};
    NativeAdrenoMemory mem;
    if(mode!=Unprepared && mode!=Kernel)
        assert(!NativeAdrenoMemory::prepareSystem(bytes,mode==WC,&prep));
    auto before=fixture.segment_calls;
    if(mode==Discard) {
        NativeAdrenoMemory::discardSystem(&prep);
    } else {
        const int status=mode==Kernel ? mem.allocate(bytes,32,false,bytes)
             : mem.allocateSystem(bytes,32,bytes,mode==WC,&prep);
        assert(!prep.descriptor);
        if(mode>=InvalidPA && mode<=Short)assert(status==kIOReturnUnsupported);
        else if(mode==NoMetadata)assert(status==kIOReturnNoMemory);
        else {
            assert(!status && mem.spanCount()==(count+run-1)/run);
            assert(cleaned==((mode==WC || mode==Kernel)?0:bytes));
            assert(fixture.prepared==1 && fixture.completed==0);
            size_t pos=0;
            for(size_t j=0;j<mem.spanCount();++j) {
                auto &s=mem.spans()[j];
                assert(s.offset==pos && s.bytes && !(s.bytes&4095));
                for(size_t k=0;k<s.bytes;k+=4096)assert(s.physical+k==pages.at((pos+k)/4096));
                pos+=s.bytes;
            }
            assert(pos==bytes && NativeAdrenoMemory::ownsAnyPage(mem.spans(),mem.spanCount()));
            auto first=mem.spans()[0];
            const auto queries=fixture.segment_calls-before;
            if(mode==Prepared || mode==ExactLimit)assert(queries==(OPT_IN?before:count));
            else assert(queries==count);
            assert(!mem.release() && !NativeAdrenoMemory::ownsAnyPage(&first,1));
        }
    }
    assert(!mem.release() && !prep.descriptor && fixture.prepared==1 && fixture.completed==1);
    assert(fixture.live.empty() && fixture.metadata.empty());
    ++cases;
}
int main() {
    for(unsigned run:{1u,2u,16u,64u,4096u})exercise(4096,run,0);
    for(unsigned n:{8u,11u,128u,257u})for(unsigned run:{1u,2u,7u,38u,512u})
        for(unsigned split:{0u,1u,5u})for(int m=Prepared;m<=Discard;++m)
            exercise(n,run,split,Mode(m));
    std::mt19937 rng(322);
    for(unsigned i=0;i<512;++i) {
        const unsigned n=rng()%256+1,run=rng()%64+1,split=rng()%12;
        exercise(n,run,split);
    }
    std::printf("prepared_runs=%d passed %u layouts and lifetime checks\n",OPT_IN,cases);
}
'''


def builder(work):
    scripts = work / 'scripts'
    scripts.mkdir()
    (scripts / 'kernel_target.py').write_text(
        "IOS_VERSION='27.0'\nTRIPLE='test'\ndef check_object(*args): pass\n")
    with patch.dict(os.environ, NX769J_GPU_TREE=str(work), **TARGET), \
            patch.object(sys, 'path', sys.path[:]), patch.dict(sys.modules):
        sys.modules.pop('kernel_target', None)
        return runpy.run_path(str(BUILDER))


class PreparedRuns(unittest.TestCase):
    def test_opt_in_requires_resident_24a446(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, TARGET):
            config = builder(Path(tmp))['prepared_runs_enabled']
            os.environ.pop(FLAG, None)
            self.assertFalse(config())
            os.environ[FLAG] = '1'
            self.assertTrue(config())
            for invalid in ({FLAG: 'yes'}, {'XNU_RESIDENT_IO': '0'},
                            {'UNIXNU_IPSW_BUILD': '20F66'}):
                with self.subTest(invalid=invalid), patch.dict(os.environ, invalid):
                    with self.assertRaisesRegex(ValueError, FLAG):
                        config()
            os.environ[FLAG] = '0'
            self.assertFalse(config())

    def test_pinned_driver_with_and_without_prepared_runs(self):
        tree = Path(os.environ.get('NX769J_GPU_TREE', ROOT.parent / 'UniXNU'))
        repo = (tree / 'components.toml').resolve().parent / 'drivers/Adreno740'
        cc = os.environ.get('CXX') or shutil.which('clang++') or shutil.which('g++')
        if not repo.is_dir() and not os.environ.get('NX769J_GPU_TREE'):
            self.skipTest('set NX769J_GPU_TREE to the resolved UniXNU tree')
        if not cc or not shutil.which('patch'):
            self.skipTest('host C++ compiler and patch required')
        pin = json.loads((ROOT / 'scripts/data/nx769j-adreno-inputs.json').read_text())['historical_r272']['adreno740_revision']
        snapshot = subprocess.check_output(['git', '-C', repo, 'archive', '--format=tar', pin])
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, TARGET):
            work = Path(tmp)
            build = builder(work)
            for enabled in (False, True):
                with self.subTest(enabled=enabled):
                    src = work / str(int(enabled))
                    with tarfile.open(fileobj=io.BytesIO(snapshot)) as files:
                        files.extractall(src, filter='data')
                    os.environ[FLAG] = str(int(enabled))
                    build['patch_historical_adreno'](src, build['prepared_runs_enabled']())
                    self.run_driver(src, cc, enabled)

    @staticmethod
    def run_driver(src, cc, enabled):
        for header in ('IOKit/IOTypes.h', 'IOKit/IOBufferMemoryDescriptor.h', 'IOKit/IOLib.h', 'kern/task.h'):
            (src / header).parent.mkdir(exist_ok=True)
            (src / header).touch()
        fixture = src / 'tests/XnuMemoryFixture.h'
        data = fixture.read_text(encoding='utf-8')
        start = data.index('++fixture.segment_calls;')
        end = data.index('\n    }', start)
        data = data[:start] + SEGMENT + data[end:]
        data = data.replace('inline MemoryFixture fixture;', '''inline MemoryFixture fixture;
#include <cassert>
#include <cstdio>
inline std::vector<uint64_t> pages;
inline size_t cut, shortAt, extra;''')
        fixture.write_text(data, encoding='utf-8')
        (src / 'runs.cpp').write_text(HOST, encoding='utf-8')
        exe = src / 'runs.exe'
        subprocess.run([cc, '-std=c++17', '-O2', *shlex.split(os.environ.get('CXXFLAGS', '')),
                        '-UNDEBUG', '-I.', '-include', fixture, f'-DOPT_IN={int(enabled)}',
                        'NativeAdrenoMemory.cpp', 'tests/HostKernelHooks.cpp', 'runs.cpp', '-o', exe],
                       cwd=src, check=True, timeout=90)
        subprocess.run([exe], check=True, timeout=20)


if __name__ == '__main__':
    unittest.main()
