"""Compile both NativeMetal commit paths in a small Objective-C++ test runtime."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT/'patches/nativemetal/ios27/experiments/0010-nx769j-compact-seeds.patch'
MM = Path('objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm')


def commit_method(path):
    source = (path/MM).read_text(encoding='utf-8')
    start = source.index('- (int32_t)_commitBatchWithLiveSeeds:')
    end = source.index('- (void)_maybeTrimOnKernelPressure', start)
    method = source[start:end]
    # Replace process logging and dispatch_once. Keep the gate, enumeration,
    # seed arrays, commit calls, result handling and sweep scheduling intact.
    a = method.index('    static dispatch_once_t cpuTagOnce;')
    b = method.index('\n    };', method.index('    auto logPassEmitPeriodic =')) + len('\n    };')
    return method[:a] + '\n    auto logPassEmitPeriodic = [](){ ++logs; };' + method[b:]


HOST = r'''
#include <algorithm>
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <pthread.h>
#include <vector>
#include <objc/runtime.h>
static unsigned lookups, sampled, commits, seeded, managed, logs, sweeps, visits, checks;
static bool locked, cpuTagDisabled, display=true;
static int supported=1, status;
static const int NM_V2_OK=0,NM_V2_ERR_BACKEND=-1;
static const unsigned NM_ADRENO750_CHIP_ID=0x43051401;
struct NmV2Device {};
struct NmV2CommandBatch {};
struct NmV2ImportSeed {uint64_t token_id;uint32_t seed,reserved;};
struct Resource {uint64_t token_id;uint32_t token_generation;};
static NmV2Device dev, other;
static NmV2CommandBatch cmd;
static struct {std::atomic<bool> active; pthread_t mainTid;
    std::atomic<unsigned> commitSeedsNs,commitSeedsTotal,commitFfiNs;} gNmCpuProf;
static uint64_t nm_v2_uptime_ns() {return 100;}
#define CLOCK_UPTIME_RAW 0
static uint64_t clock_gettime_nsec_np(int){return 0;}
static bool nx_display_scheduler(){return display;}
static int nm_v2_nx_omit_surface_seeds(NmV2Device *d,const NmV2CommandBatch *b,uint64_t generation) {
    assert(!locked && d==&dev && b==&cmd && generation==1);
    ++checks; return supported;
}
static unsigned IOSurfaceGetSeed(unsigned value) {assert(locked);++sampled;return value;}
static unsigned nm_v2_batch_import_roots(NmV2Device *,NmV2CommandBatch *,uint64_t *ids,unsigned capacity) {
    assert(!locked && capacity==128);++lookups;
    for(unsigned j=0;j<32;++j)ids[j]=j+1;
    ids[32]=999;
    return 33;
}
static int nm_v2_batch_commit(NmV2Device *,NmV2CommandBatch *,uint64_t *fence) {
    assert(!locked);++commits;
    *fence=status?0:51;return status;
}
static int nm_v2_batch_commit_with_seeds(NmV2Device *d,NmV2CommandBatch *b,
        const NmV2ImportSeed *seeds,unsigned count,uint64_t *fence) {
    ++seeded;
    for(unsigned i=0;i<count;++i) {
        if(seeds[i].reserved) {assert(seeds[i].token_id==999 && seeds[i].seed==1);++managed;}
        else assert(seeds[i].seed==seeds[i].token_id);
    }
    return nm_v2_batch_commit(d,b,fence);
}
enum {NMV2IoSurfaceRootStateActive=1,NMV2IoSurfaceRootStateIdle=2,NMV2NoCopyRootStateActive=1};
__attribute__((objc_root_class)) @interface Base { Class isa; }
+ (id)new;
@end
@implementation Base
+ (id)new {return class_createInstance(self,0);}
@end
@interface Cond:Base
- (void)lock;
- (void)unlock;
@end
@implementation Cond
- (void)lock {assert(!locked);locked=true;}
- (void)unlock {assert(locked);locked=false;}
@end
struct Enumeration {unsigned long state;id *itemsPtr;unsigned long *mutationsPtr;unsigned long extra[5];};
@interface List:Base {@public id items[256];unsigned long length;}
- (unsigned long)count;
- (unsigned long)countByEnumeratingWithState:(Enumeration*)s objects:(id*)items count:(unsigned long)n;
@end
@implementation List
- (unsigned long)count {return length;}
- (unsigned long)countByEnumeratingWithState:(Enumeration*)s objects:(id*)unused count:(unsigned long)n {
    assert(locked);
    if(s->state)return 0;
    s->state=1;s->itemsPtr=items;s->mutationsPtr=&length;
    if(length>1)visits+=length;
    return length;
}
@end
@interface Box:Base {@public NmV2Device *_dev;}
@end
@implementation Box
@end
@interface NMV2IoSurfaceRoot:Base {
@public BOOL _isNoCopyReservation;unsigned _state,_iosurface;Resource _res;
    std::atomic<bool> _cpuMappedDirectly;
}
@end
@implementation NMV2IoSurfaceRoot
@end
@interface NMV2NoCopyImportRoot:Base {
@public Box *_backendBox; unsigned _state; Resource _res;
    BOOL _vmVerified,_allViewsManaged,_managedTagDraining,_retiringForDealloc,_countedUnverified;
    std::atomic<bool> _allViewsManagedAtomic;
    std::atomic<unsigned> _refCount;
}
@end
@implementation NMV2NoCopyImportRoot
@end
@interface State:Base {
@public NmV2Device *_dev; Box *_backendBox; Cond *_ioSurfaceRootCond; List *_liveIoSurfaceRoots,*_liveNoCopyRoots;
    std::atomic<uint64_t> _cpuDirtyEpoch;
    struct {unsigned chip_id;uint64_t address_space_generation;} _devInfo;
    std::atomic<unsigned> _liveNoCopyTotalCount;
    unsigned _liveUnverifiedNoCopyCount;
    BOOL _ioSurfaceCacheClosing,_ioSurfaceCacheFaulted,_directCommitLock;
}
@end
@implementation State
- (void)_scheduleIoSurfaceSweepForDeadlineNs:(uint64_t)deadline {
    assert(!locked && deadline==3000000100ULL); ++sweeps;
}
@METHOD@
@end
int main(){
    unsetenv("NATIVE_METAL_DISABLE_MANAGED_NOCOPY_CPU_TAG");
    State *st=[State new];
    st->_dev=&dev;st->_backendBox=[Box new];st->_backendBox->_dev=&dev;
    st->_directCommitLock=YES;st->_ioSurfaceRootCond=[Cond new];
    st->_devInfo={NM_ADRENO750_CHIP_ID,1};
    st->_liveIoSurfaceRoots=[List new];st->_liveNoCopyRoots=[List new];
    for(unsigned i=1;i<=256;++i){
        auto *r=[NMV2IoSurfaceRoot new];r->_state=1;r->_iosurface=i;r->_res={i,1};
        st->_liveIoSurfaceRoots->items[i-1]=r;
    }
    st->_liveIoSurfaceRoots->length=256;
    auto *nc=[NMV2NoCopyImportRoot new];
    nc->_backendBox=st->_backendBox;nc->_state=1;nc->_vmVerified=YES;nc->_refCount=1;nc->_res={999,1};
    st->_liveNoCopyRoots->items[0]=nc;st->_liveNoCopyRoots->length=1;st->_liveNoCopyTotalCount=1;
    auto submit=[&](bool fast) {
        uint64_t fence=123;
        const unsigned before=seeded, calls=commits, start=sweeps;
        const auto epoch=st->_cpuDirtyEpoch.load();
        assert([st _commitBatchWithLiveSeeds:&cmd outFence:&fence]==status);
        assert(!locked && st->_cpuDirtyEpoch==epoch+1 && commits==calls+1);
        assert(seeded==before+unsigned(!fast) && logs==sweeps && sweeps==start+unsigned(!status));
        assert(fence==(status?0:51));
    };
    for(unsigned i=0;i<64;++i)submit(TRIAL);
    assert(lookups==(TRIAL?0u:64u) && sampled==(TRIAL?0u:2048u) && visits==(TRIAL?0u:16384u));
    std::printf("trial=%d commits=%u queries=%u root_visits=%u seed_reads=%u checks=%u sweeps=%u\n",
        TRIAL,commits,lookups,visits,sampled,checks,sweeps);
    nc->_allViewsManaged=YES;nc->_allViewsManagedAtomic=true;
    submit(false);assert(managed==1);
    nc->_allViewsManaged=NO;submit(false);nc->_allViewsManagedAtomic=false;
    for(auto *p:{&st->_ioSurfaceCacheClosing,&st->_ioSurfaceCacheFaulted,&nc->_retiringForDealloc,
                 &nc->_managedTagDraining,&nc->_countedUnverified}) {*p=YES;submit(false);*p=NO;}
    nc->_state=0;submit(false);nc->_state=1;
    nc->_vmVerified=NO;submit(false);nc->_vmVerified=YES;
    nc->_refCount=0;submit(false);nc->_refCount=1;
    nc->_res.token_id=0;submit(false);nc->_res.token_id=999;
    nc->_res.token_generation=2;submit(false);nc->_res.token_generation=1;
    nc->_backendBox=nil;submit(false);nc->_backendBox=st->_backendBox;
    st->_backendBox->_dev=&other;submit(false);st->_backendBox->_dev=&dev;
    st->_liveUnverifiedNoCopyCount=1;submit(false);st->_liveUnverifiedNoCopyCount=0;
    st->_liveNoCopyTotalCount=2;submit(false);st->_liveNoCopyTotalCount=1;
    display=false;submit(false);display=true;
    st->_devInfo.chip_id=1;submit(false);st->_devInfo.chip_id=NM_ADRENO750_CHIP_ID;
    st->_directCommitLock=NO;submit(false);st->_directCommitLock=YES;
    for(auto v:{0,-99,2}){supported=v;submit(false);}
    supported=1;status=-99;submit(TRIAL);
    cpuTagDisabled=true;submit(true);
}
'''


class SeedTrial(unittest.TestCase):
    def test_stage_two_isolated_archives(self):
        repo = os.getenv('NX769J_NATIVE_SEED_REPO')
        if not repo:
            self.skipTest('set NX769J_NATIVE_SEED_REPO to the pinned NativeMetal checkout')
        with tempfile.TemporaryDirectory() as folder:
            reports = []
            for mode in ('control', 'trial'):
                out = Path(folder)/mode
                cmd = [sys.executable, '-B', str(ROOT/'scripts/nx769j_gpu_seed_trial.py'),
                       '--repo', repo, '--out', str(out)]
                if mode == 'trial':
                    cmd.append('--compact-seeds')
                subprocess.run(cmd, check=True, timeout=60)
                report = json.loads((out/'sources.json').read_bytes())
                self.assertEqual(report['compact_seeds'], mode == 'trial')
                self.assertEqual(len(report['series']), 10 if mode == 'trial' else 9)
                packed = out/'sources.tar.gz'
                self.assertEqual(hashlib.sha256(packed.read_bytes()).hexdigest(), report['sha256'])
                with tarfile.open(packed) as archive:
                    self.assertEqual(archive.extractfile('NativeMetal/'+MM.as_posix()).read(),
                                     (out/'NativeMetal'/MM).read_bytes())
                self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
                reports.append(report)
            old, new = [r['outputs'] for r in reports]
            self.assertEqual(old.keys(), new.keys())
            self.assertEqual({k for k in old if old[k] != new[k]},
                             {MM.as_posix(), 'rust/native-metal-v2-ffi/src/lib.rs'})

    def test_experiment_not_in_default_series(self):
        self.assertTrue(EXPERIMENT.is_file())
        self.assertNotIn(EXPERIMENT.name, (EXPERIMENT.parents[1]/'series').read_text())

    def test_real_commit_method(self):
        base, trial = (os.getenv('NX769J_NATIVE_SEED_'+k) for k in ('BASE', 'TRIAL'))
        if not base or not trial:
            self.skipTest('set NX769J_NATIVE_SEED_BASE and NX769J_NATIVE_SEED_TRIAL')
        cc, gcc = shutil.which('clang++'), shutil.which('gcc')
        if not cc or not gcc:
            self.skipTest('requires host Clang and GNU Objective-C runtime')
        include = Path(subprocess.check_output([gcc, '-print-file-name=include'], text=True).strip())
        if not (include/'objc/runtime.h').is_file():
            self.skipTest('GNU Objective-C headers required')
        self.assertEqual(hashlib.sha256((Path(base)/MM).read_bytes().replace(b'\r\n',b'\n')).hexdigest(),
                         'f676e78412a250a1f78e186a3d1908e9cbbf22fa3125d41fd314dbe5e58dea9f')
        with tempfile.TemporaryDirectory() as folder:
            src, exe = Path(folder)/'commit.mm', Path(folder)/'commit'
            for mode, directory in enumerate((base, trial)):
                src.write_text(HOST.replace('@METHOD@', commit_method(Path(directory))), encoding='utf-8')
                subprocess.run([cc, '-std=c++20', '-O2', '-UNDEBUG', '-Wall', '-Werror',
                                '-Wno-unused-function', '-Wno-unused-variable', '-I', str(include),
                                '-DTRIAL='+str(mode), src, '-lobjc', '-o', exe], check=True, timeout=60)
                subprocess.run([exe], check=True, timeout=20, cwd=folder)


if __name__ == '__main__':
    unittest.main()
