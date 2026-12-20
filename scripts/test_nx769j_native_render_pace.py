"""Check the R72 compositor submission policy and exercise the real Objective-C queue."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PATCH = Path(__file__).resolve().parents[1] / "patches/nativemetal/ios27/0030-ios27-render-pacing.patch"
TEXT = PATCH.read_text(encoding="utf-8")
POST = "\n".join(line[1:] for line in TEXT.splitlines()
                 if line.startswith((" ", "+")) and not line.startswith("+++"))
POLICY = POST[POST.index("static inline bool nx_plain_render_submit"):POST.index("static BOOL nm_v2_use_realtime")]
WRITER = PATCH.with_name("0032-ios27-surface-writer.patch").read_text(encoding="utf-8")
SYNC = "\n".join(line[1:] for line in WRITER.splitlines()
                 if line.startswith("+") and not line.startswith("+++"))
SYNC = SYNC[SYNC.index("static inline bool nx_surface_write"):SYNC.index("    BOOL _nxSurfaceWriter")]
SOURCE = Path(os.environ.get("NX769J_RENDER_SOURCE", "/mnt/d/Unixnu-build/native72/src"))
MM = Path("objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm")
CXX = shutil.which("clang++") or shutil.which("g++")
HARNESS = r"""#import <Foundation/Foundation.h>
#include <cassert>
#include <atomic>
#include <vector>
#define NMV2_LOCK(x) @synchronized(x)
constexpr unsigned NM_ADRENO750_CHIP_ID = 0x43051401;
static bool display = true;
static bool nx_display_scheduler() { return display; }
@POLICY@

@interface CountingCondition : NSCondition {
@public unsigned locks;
}
@end
@implementation CountingCondition
- (void)lock { [super lock]; ++locks; }
@end

struct NmV2ImportSeed { uint64_t token_id; uint32_t seed, reserved; };
struct NmV2CommandBatch {};
constexpr int NM_V2_ERR_BACKEND=-1;
constexpr int NMV2IoSurfaceRootStateActive=1, NMV2IoSurfaceRootStateIdle=2;
constexpr int NMV2NoCopyRootStateActive=3;
struct Resource {uint64_t token_id;};
@interface NMV2IoSurfaceRoot : NSObject {
@public BOOL _isNoCopyReservation; unsigned _iosurface, _state;
    Resource _res; std::atomic<bool> _cpuMappedDirectly;
}
@end
@implementation NMV2IoSurfaceRoot
@end
@interface NMV2NoCopyImportRoot : NSObject {
@public BOOL _allViewsManaged, _retiringForDealloc; unsigned _state; Resource _res;
}
@end
@implementation NMV2NoCopyImportRoot
@end
static unsigned seedCalls, count, managed;
static unsigned IOSurfaceGetSeed(unsigned value) {++seedCalls;return value;}
static int32_t nm_v2_batch_commit(void *, NmV2CommandBatch *, uint64_t *fence) {
    count=managed=0;
    *fence=51;
    return 0;
}
static int32_t nm_v2_batch_commit_with_seeds(void *, NmV2CommandBatch *, const NmV2ImportSeed *seeds,
                                             uint32_t n, uint64_t *fence) {
    count=n;
    managed=0;
    for (unsigned j=0;j<n;++j) managed += seeds[j].reserved;
    *fence=51;
    return 0;
}
@interface NMV2DeviceState : NSObject {
@public
    std::atomic<uint64_t> _diagInlineSubmitCount, _diagQueuedSubmitCount, _nxPlainSubmitCount;
    std::atomic<uint64_t> _nxInlineHeadCount, _cpuDirtyEpoch;
    std::atomic<bool> _nxSawManagedRoot;
    struct {unsigned chip_id;} _devInfo;
    CountingCondition *_ioSurfaceRootCond;
    NSMutableArray *_liveIoSurfaceRoots, *_liveNoCopyRoots;
    void *_dev;
}
@end
@implementation NMV2DeviceState
@SEEDS@
@end

static NMV2DeviceState *nm_v2_state(NMV2DeviceState *d){return d;}
static thread_local const void *tNMV2ActiveSubmitQueue;
static thread_local const void *tNMV2ActiveCallbackQueue, *tNMV2ActiveScheduledCB, *tNMV2ActiveCompletedCB;
struct NMV2ThreadPtrScope {
    const void **addr, *prior;
    NMV2ThreadPtrScope(const void **a, const void *now):addr(a),prior(*a){*addr=now;}
    ~NMV2ThreadPtrScope(){*addr=prior;}
};
struct NMV2FramePacingAPI {
    void *svc, *selCommitted;
    void (*cbCommitted)(void*,void*,void*,double);
};
static double nm_v2_uptime_sec(){return 0;}
static const NMV2FramePacingAPI *nm_v2_fp_api(){return nullptr;}
constexpr int MTLCommandBufferStatusCommitted=2;
@class NMV2ResidencySet;
@interface NMV2CmdSegment : NSObject {
@public NSArray *_shadowSyncs, *_deferredUboCopies;
}
@end
@implementation NMV2CmdSegment
@end
@interface Texture : NSObject {
@public id _iosurfaceShadowRoot, _plane1ShadowRoot;
}
@end
@implementation Texture
@end
@interface NMV2PendingPresent : NSObject {
@public Texture *_texture;
}
@end
@implementation NMV2PendingPresent
@end
@interface NMV2CommandBuffer : NSObject {
@public
    unsigned _status, _submitSeq, runs, overlapChecks;
    BOOL _enqueuedInQueue, _committedFlag, _waitFlagAtCommit, _hasEventWaits, _hasSegmentsAtCommit;
    BOOL _hasShadowAtCommit, _queuedForSubmit, _fpTracked, lateShadow, _nxSurfaceWriter;
    NSArray *_segments, *_curBatchShadowSyncs, *_committedShadowWriteRoots;
    NSArray *_curBatchDeferredUboCopies, *_presentedDrawables;
    dispatch_block_t nested;
}
@end
@implementation NMV2CommandBuffer
- (void)_runCommitTimeUboCopies {}
- (void)useResidencySet:(id)rs {}
- (void)_registerCommittedShadowWritesIfNeeded {}
- (BOOL)_hasAnyDirectShadowOverlapForDeviceState:(id)st {return ++overlapChecks == 2 && lateShadow;}
- (void)_executeCommitOnSubmitQueue { ++runs; if(nested) nested(); }
@end
@interface Queue : NSObject {
@public
    CountingCondition *_queueCond;
    NSMutableArray *_enqueuedOrder, *_readyToSubmit, *_inFlightCommitted;
    NMV2CommandBuffer *_currentExecutingCB;
    NSArray *_residencySets;
    NMV2DeviceState *_device;
    unsigned _issuedSubmitSeq, _finishedSubmitSeq, _pendingSubmitCount, _pendingEventWaitSubmitCount;
    unsigned _queueCondWaiters;
    BOOL _submitExecuting, _submitWorkerDispatched, autoDrain;
}
- (void)_drainSubmitWorker;
@end
@implementation Queue
- (instancetype)init {
    self=[super init];
    _device=[NMV2DeviceState new];
    _queueCond=[CountingCondition new];
    _readyToSubmit=[NSMutableArray new];
    _enqueuedOrder=[NSMutableArray new];
    _inFlightCommitted=[NSMutableArray new];
    return self;
}
- (BOOL)_isOnSubmitQueue {return NO;}
- (void)_scheduleSubmitDrainLocked {
    assert(!_submitExecuting && !_submitWorkerDispatched);
    _submitWorkerDispatched=YES;
    if(autoDrain) dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
        [self _drainSubmitWorker];
    });
}
@SUBMIT@
@end

int main() {
    @autoreleasepool {
        unsetenv("NM_V2_DISABLE_CPU_TAG");
        unsetenv("NATIVE_METAL_DISABLE_MANAGED_NOCOPY_CPU_TAG");
        NMV2DeviceState *st=[NMV2DeviceState new];
        st->_dev=(__bridge void*)st;
        st->_devInfo.chip_id=NM_ADRENO750_CHIP_ID;
        st->_ioSurfaceRootCond=[CountingCondition new];
        st->_liveIoSurfaceRoots=[NSMutableArray new];
        st->_liveNoCopyRoots=[NSMutableArray new];
        for(unsigned i=0;i<256;++i) {
            NMV2IoSurfaceRoot *r=[NMV2IoSurfaceRoot new];
            r->_res.token_id=i+1;
            r->_iosurface=i+1;
            r->_state=(i & 1) ? NMV2IoSurfaceRootStateIdle : NMV2IoSurfaceRootStateActive;
            [st->_liveIoSurfaceRoots addObject:r];
        }
        NmV2CommandBatch b{};
        uint64_t fence=0;
        for (bool active : {false,true}) {
            display=active;
            seedCalls=st->_ioSurfaceRootCond->locks=0;
            assert([st _commitBatchWithLiveSeeds:&b outFence:&fence]==0 && fence==51);
            assert(count==(active?0:256) && seedCalls==count);
            assert(st->_ioSurfaceRootCond->locks==(active?0:1));
            Queue *q=[Queue new];
            NMV2CommandBuffer *cb=[NMV2CommandBuffer new];
            [q _commitBuffer:cb preferInline:YES];
            assert(cb->runs==1 && cb->overlapChecks==2);
            assert(!q->_submitExecuting && !q->_submitWorkerDispatched && !q->_pendingSubmitCount);
            assert(q->_finishedSubmitSeq==1 && q->_inFlightCommitted.count==0);
            assert(q->_queueCond->locks==(active?2:4));
            printf("display=%d seed_reads=%u surface_locks=%u fifo_locks=%u\n",
                   active, seedCalls, st->_ioSurfaceRootCond->locks, q->_queueCond->locks);
        }
        NMV2NoCopyImportRoot *root=[NMV2NoCopyImportRoot new];
        root->_allViewsManaged=YES;
        root->_state=NMV2NoCopyRootStateActive;
        root->_res.token_id=999;
        [st->_liveNoCopyRoots addObject:root];
        st->_nxSawManagedRoot.store(true);
        assert([st _commitBatchWithLiveSeeds:&b outFence:&fence]==0 && count==257 && managed==1);
        assert(st->_cpuDirtyEpoch.load()==3 && st->_nxPlainSubmitCount.load()==1);
        for(unsigned kind=0; kind<5; ++kind) {
            Queue *q=[Queue new];
            NMV2CommandBuffer *cb=[NMV2CommandBuffer new];
            if(kind==0) cb->lateShadow=YES;
            if(kind==1) cb->_hasEventWaits=YES;
            if(kind==2) cb->_curBatchDeferredUboCopies=@[@1];
            if(kind==3) cb->_segments=@[[NMV2CmdSegment new]];
            [q _commitBuffer:cb preferInline:kind!=4];
            assert(cb->runs==0 && q->_submitWorkerDispatched && !q->_submitExecuting);
            assert(q->_readyToSubmit.firstObject==cb && q->_currentExecutingCB==nil);
            [q _drainSubmitWorker];
            assert(cb->runs==1 && !q->_submitWorkerDispatched && !q->_pendingSubmitCount);
            assert(q->_finishedSubmitSeq==1 && !q->_inFlightCommitted.count);
        }
        Queue *q=[Queue new];
        NMV2CommandBuffer *first=[NMV2CommandBuffer new], *second=[NMV2CommandBuffer new];
        first->nested=^{
            [q _commitBuffer:second preferInline:YES];
            assert(q->_pendingSubmitCount==2 && !second->runs);
        };
        [q _commitBuffer:first preferInline:YES];
        assert(first->runs==1 && !second->runs && q->_submitWorkerDispatched);
        assert(q->_finishedSubmitSeq==1 && q->_readyToSubmit.firstObject==second);
        [q _drainSubmitWorker];
        assert(second->runs==1 && q->_finishedSubmitSeq==2 && !q->_pendingSubmitCount);
        assert(!q->_submitExecuting && !q->_submitWorkerDispatched && !q->_inFlightCommitted.count);
        q=[Queue new];
        first=[NMV2CommandBuffer new]; second=[NMV2CommandBuffer new];
        first->_enqueuedInQueue=YES;
        [q->_enqueuedOrder addObject:first];
        [q _commitBuffer:second preferInline:YES];
        assert(!first->runs && !second->runs);
        [q _commitBuffer:first preferInline:YES];
        assert(first->runs==1 && second->runs==0 && first->_submitSeq==1 && second->_submitSeq==2);
        [q _drainSubmitWorker];
        assert(second->runs==1 && q->_finishedSubmitSeq==2 && !q->_pendingSubmitCount);
        assert(!tNMV2ActiveSubmitQueue);
        if (writerEnabled) {
            Queue *sync=[Queue new];
            sync->autoDrain=YES;
            NMV2CommandBuffer *writer=[NMV2CommandBuffer new];
            writer->_nxSurfaceWriter=YES;
            [sync _commitBuffer:writer preferInline:NO];
            [sync->_queueCond lock];
            assert(writer->runs==1 && sync->_finishedSubmitSeq==1 && !sync->_queueCondWaiters);
            [sync->_queueCond unlock];
            Queue *blocked=[Queue new];
            writer=[NMV2CommandBuffer new];
            writer->_nxSurfaceWriter=YES;
            [blocked _commitBuffer:writer preferInline:NO];
            assert(!writer->runs && !blocked->_finishedSubmitSeq && !blocked->_queueCondWaiters);
            [blocked _drainSubmitWorker];
            assert(writer->runs==1 && blocked->_finishedSubmitSeq==1);
        }
    }
}
"""


class RenderPolicy(unittest.TestCase):
    @unittest.skipUnless(CXX, "requires a C++ compiler")
    def test_surface_write_and_queue_guards(self):
        code = """
#include <cassert>
#include <cstdint>
#include <vector>
struct NMV2PhysRange {uint32_t iosurfaceId; uint64_t fallbackSurfPtr, byteExtent;};
""" + SYNC + """
int main() {
    for (unsigned m=0; m<128; ++m) {
        const std::vector<NMV2PhysRange> writes={{0,0,8192},{m&16,m&32,m&64}};
        const bool target = (m&8) || ((m&48) && (m&64));
        assert(nx_sync_writer(m&1,m&2,m&4,m&8,writes)==((m&7)==1 && target));
        assert(nx_drain_writer(m&1,m&2,m&4,m&8,m&16,m&32)==((m&63)==7));
    }
    assert(!nx_sync_writer(true,false,false,false,{}));
}
"""
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder)/"writers"
            subprocess.run([CXX, "-std=c++20", "-Wall", "-Werror", "-x", "c++", "-", "-o", str(exe)],
                           input=code, text=True, check=True)
            subprocess.run([str(exe)], check=True)

    def test_critical_section(self):
        # The actual submission, pre-fault checks and epoch remain under the
        # lock. Sampling and sweep work follow both unlocks, including no lease.
        self.assertEqual(POST.count("if (crc == NM_V2_OK) [self _nxDidSubmitBatch];"), 2)
        self.assertEqual(POST.count("[_directCommitLock unlock];\n        if (crc == NM_V2_OK)"), 2)
        self.assertIn("_cpuDirtyEpoch.fetch_add(1ULL, std::memory_order_acq_rel)", POST)
        self.assertIn("_nxSawManagedRoot.store(true, std::memory_order_release)", POST)
        self.assertIn("_nxSawManagedRoot.load(std::memory_order_acquire)", POST)
        self.assertEqual(POST.count("if (!_faultedDirectRanges.empty())"), 2)
        self.assertIn("_hasFaultedDirectRangeOverlappingLocked:d.range", POST)
        self.assertIn("_hasFaultedDirectRangeOverlappingLocked:wr", POST)
        self.assertIn("_hasFaultedDirectRangeOverlappingLocked:rr", POST)
        self.assertIn("retiredToRecycle = _retainedObjects;\n                _retainedObjects = nil;", POST)
        self.assertIn("else if (wrc == NM_V2_OK && recycleSt", POST)
        self.assertNotIn("-                toQuarantine =", TEXT)

    @unittest.skipUnless(CXX, "requires a C++ compiler")
    def test_guards(self):
        code = """
#include <cassert>
#include <cstddef>
#include <cstdint>
constexpr uint32_t NM_ADRENO750_CHIP_ID = 0x43051401;
""" + POLICY + """
int main() {
    for (unsigned i=0; i<8; ++i) {
        auto chip=(i&2) ? NM_ADRENO750_CHIP_ID : 0x43050a01;
        assert(nx_plain_render_submit(i&1,chip,i&4)==(i==3));
    }
    for (unsigned i=0; i<64; ++i) for (size_t count=0; count<4; ++count) {
        bool claim=nx_claim_render_head(i&1,i&2,i&4,i&8,i&16,i&32,count);
        assert(claim == (i==1 && count==1));
    }
}
"""
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "policy"
            subprocess.run([CXX, "-std=c++20", "-x", "c++", "-", "-o", str(exe)],
                           input=code, text=True, check=True)
            subprocess.run([str(exe)], check=True)

    @unittest.skipUnless((SOURCE / MM).is_file(), "set NX769J_RENDER_SOURCE to R71 or R72")
    def test_submit_backend(self):
        # A missing seed must conservatively clean, never untrack the BO.
        backend = (SOURCE / "rust/backend-xnu-adreno/src/lib.rs").read_text(encoding="utf-8")
        ffi = (SOURCE / "rust/native-metal-v2-ffi/src/lib.rs").read_text(encoding="utf-8")
        self.assertIn("batch_commit_impl(dev, batch, &[], out_fence_value)", ffi)
        self.assertIn("if import_seeds.is_empty()", ffi)
        self.assertIn("params_flags::SUBMIT_MANIFEST_SEED", backend)
        self.assertIn("NativeAdrenoAbiSubmitAccessLegacy", backend)
        self.assertIn("if kernel_has_seed", backend)

    @unittest.skipUnless(sys.platform == "darwin" and (SOURCE / MM).is_file(),
                         "set NX769J_RENDER_SOURCE on a Mac for Objective-C execution")
    def test_real_queue_and_root_scan(self):
        with tempfile.TemporaryDirectory() as d:
            source = Path(d) / MM
            source.parent.mkdir(parents=True)
            shutil.copyfile(SOURCE / MM, source)
            if "nx_claim_render_head(" not in source.read_text(encoding="utf-8"):
                subprocess.run(["git", "apply", "--whitespace=error-all", str(PATCH)], check=True, cwd=d)
            text = source.read_text(encoding="utf-8")
            start = text.index("- (int32_t)_commitBatchWithLiveSeeds:")
            seeds = text[start:text.index("- (void)_maybeTrimOnKernelPressure", start)]
            start = text.index("- (void)_commitBuffer:", text.index("@implementation NMV2CommandQueue\n"))
            commit = text[start:text.index("- (id<MTLCommandBuffer>)commandBuffer {", start)]
            writer = "nx_drain_writer(" in commit
            policy = POLICY + ("\nconstexpr bool writerEnabled=true;\n" +
                               SYNC[SYNC.index("static inline bool nx_drain_writer"):]
                               if writer else "\nconstexpr bool writerEnabled=false;\n")
            code = HARNESS.replace("@POLICY@", policy).replace("@SEEDS@", seeds).replace("@SUBMIT@", commit)
            exe = Path(d) / "render"
            subprocess.run(["xcrun", "--sdk", "macosx", "clang++", "-std=c++20", "-fobjc-arc",
                            "-fblocks", "-framework", "Foundation", "-x", "objective-c++", "-", "-o", str(exe)],
                           input=code, text=True, check=True)
            subprocess.run([str(exe)], check=True, cwd=d, timeout=10)


if __name__ == "__main__":
    unittest.main()
