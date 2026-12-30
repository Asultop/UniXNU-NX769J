"""Check the optional R272 writer patch with a host compiler and a staged tree."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT/'patches/nativemetal/ios27/experiments/0010-nx769j-defer-writer.patch'
STAGE = ROOT/'scripts/nx769j_gpu_seed_trial.py'
MM = Path('objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm')
CONTROL = 'f676e78412a250a1f78e186a3d1908e9cbbf22fa3125d41fd314dbe5e58dea9f'
TRIAL = os.getenv('NX769J_NATIVE_WRITER_TRIAL')


def between(source, start, stop):
    first = source.index(start)
    return source[first:source.index(stop, first)]


GATES = r'''
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <vector>
using BOOL=bool;
constexpr bool YES=true, NO=false;
constexpr uint32_t NM_ADRENO750_CHIP_ID=0x43051401;
struct Range {uint32_t iosurfaceId; uint64_t byteExtent;};
struct Token {uint32_t token_id, token_generation;};
struct NMV2DirectAccessRecord {Range range; Token token; bool isWrite;};
struct List {unsigned count=0;};
struct Device {bool _dev=true, _completionQueue=true; uint32_t chip=NM_ADRENO750_CHIP_ID;};
static uint32_t nm_v2_state_chip_id(Device *st){return st->chip;}
@HELPER@
struct Buffer {
    bool _nxQueuedWriter=false, _nxSurfaceWriter=true, _hasExternalIosurfaceWrite=true;
    bool _nxConversionOnly=false, _hasShadowAtCommit=false, _hasSegmentsAtCommit=false;
    bool _waitFlagAtCommit=false, _hasTailSignalsAtCommit=false, _error=false;
    List _pendingEventSignals, _committedShadowWriteRoots, coalescedFollowers;
    List waits, segs, tailExplicitShadowSyncs, mergedTailShadowSyncs;
    bool tailCommitOk=true, allSubmittedFencesRetired=true;
    bool tailReservationsHeld=false, hasShadowedPresent=false, hasDirectCaptureWrite=false;
    bool hasAnyPresent=false, runInline=false;
    uint64_t nxDrain=8, _committedDirectWriteId=7, submittedFence=51, _fenceValue=51;
    uint64_t lastAsyncSegFence=0, tailDirectLeaseId=3;
    Device device;
    Device *st=&device;
    std::vector<NMV2DirectAccessRecord> tailDirectAccesses{
        {{9,256},{1,1},true}, {{20,512},{2,1},false}, {{9,256},{1,1},true}};
    bool defer() {
        Buffer *cb=this;
        @GATE@
        assert(needSyncRetire==(tailReservationsHeld || hasShadowedPresent ||
                                 (_nxSurfaceWriter && !nxDeferredWriter)));
        return nxDeferredWriter;
    }
};
int main(int argc, char **){
    if(argc>1){assert(!Buffer{}.defer());return 0;}
    assert(Buffer{}.defer());
    for(auto flag:{&Buffer::_nxSurfaceWriter,&Buffer::_hasExternalIosurfaceWrite,
                   &Buffer::tailCommitOk,&Buffer::allSubmittedFencesRetired}){
        Buffer b;b.*flag=false;assert(!b.defer());
    }
    for(auto flag:{&Buffer::_nxConversionOnly,&Buffer::_hasShadowAtCommit,&Buffer::_hasSegmentsAtCommit,
                   &Buffer::_waitFlagAtCommit,&Buffer::_hasTailSignalsAtCommit,&Buffer::_error,
                   &Buffer::tailReservationsHeld,&Buffer::hasShadowedPresent,&Buffer::hasDirectCaptureWrite,
                   &Buffer::hasAnyPresent,&Buffer::runInline}){
        Buffer b;b.*flag=true;assert(!b.defer());
    }
    for(auto list:{&Buffer::_pendingEventSignals,&Buffer::_committedShadowWriteRoots,
                   &Buffer::coalescedFollowers,&Buffer::waits,&Buffer::segs,
                   &Buffer::tailExplicitShadowSyncs,&Buffer::mergedTailShadowSyncs}){
        Buffer b;(b.*list).count=1;assert(!b.defer());
    }
    for(auto value:{&Buffer::nxDrain,&Buffer::_committedDirectWriteId,&Buffer::submittedFence,
                    &Buffer::_fenceValue,&Buffer::tailDirectLeaseId}){
        Buffer b;b.*value=0;assert(!b.defer());
    }
    {Buffer b;b.lastAsyncSegFence=50;assert(!b.defer());}
    {Buffer b;b._fenceValue=52;assert(!b.defer());}
    {Buffer b;b.st=nullptr;assert(!b.defer());}
    {Buffer b;b.device.chip^=1;assert(!b.defer());}
    {Buffer b;b.device._dev=false;assert(!b.defer());}
    {Buffer b;b.device._completionQueue=false;assert(!b.defer());}
    {Buffer b;b.tailDirectAccesses.clear();assert(!b.defer());}
    {Buffer b;for(auto &a:b.tailDirectAccesses)a.isWrite=false;assert(!b.defer());}
    for(const auto &bad:std::vector<NMV2DirectAccessRecord>{
        {{0,256},{1,1},true},{{10,256},{1,1},true},{{9,0},{1,1},true},
        {{9,256},{0,1},true},{{9,256},{1,0},true}}){
        Buffer b;b.tailDirectAccesses.back()=bad;assert(!b.defer());
    }
}
'''


# Run the real post-submit block against a deterministic, manually stepped FIFO.
# The fixture stands in for the driver, lease manager and Objective-C runtime queues.
COMPLETION = r'''
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <vector>
#include <objc/runtime.h>
using Block=void (^)(void);
extern "C" void *_Block_copy(const void *);
extern "C" void _Block_release(const void *);
static std::vector<Block> fifo;
static unsigned waits=0,completions=0;
static constexpr int NM_V2_OK=0, NM_V2_ERR_TIMEOUT=-22;
static int nm_v2_wait_fence(void *dev,uint64_t fence,uint64_t budget){
    assert(dev && budget==999 && fence==51+waits && waits==completions);
    ++waits; return fence==52 ? NM_V2_ERR_TIMEOUT : fence==53 ? -8 : NM_V2_OK;
}
__attribute__((objc_root_class)) @interface Base {Class isa;}
+ (id)new;
- (void)lock;
- (void)unlock;
- (void)broadcast;
@end
@implementation Base
+ (id)new {return class_createInstance(self,0);}
- (void)lock {assert(false);}
- (void)unlock {assert(false);}
- (void)broadcast {assert(false);}
@end
@interface Device:Base {
@public void *_dev;
    std::atomic<unsigned> _pendingDeferredPresents;
}
- (void)_dispatchCompletion:(Block)block;
@end
@implementation Device
- (void)_dispatchCompletion:(Block)block {fifo.push_back((Block)_Block_copy(block));}
@end
struct Enumeration {unsigned long state;id *items;unsigned long *mutations;unsigned long extra[5];};
@interface List:Base
- (unsigned long)count;
- (unsigned long)countByEnumeratingWithState:(Enumeration*)s objects:(id*)v count:(unsigned long)n;
@end
@implementation List
- (unsigned long)count {return 0;}
- (unsigned long)countByEnumeratingWithState:(Enumeration*)s objects:(id*)v count:(unsigned long)n {return 0;}
@end
#define NMV2_LOCK(self) if(true)
@interface NMV2CommandBuffer:Base {
@public std::atomic<uint8_t> _directWaitState;
    uint64_t _directWaitFence, _directWaitTailDirectLeaseId, _directWaitDeadlineNs;
    int32_t _directWaitCommitRc;
    BOOL _directWaitAllRetired,_directWaitTailCommitOk;
    Base *_waitCond;
    unsigned _waitCondWaiters;
    BOOL issued,done,quarantined;
}
- (void)submit:(uint64_t)submittedFence device:(Device *)st;
- (void)_completeWithWaitCode:(int32_t)rc fenceRetired:(BOOL)retired deviceState:(Device *)st
    tailShadowSyncs:(List *)sync tailReservationsHeld:(BOOL)held tailCommitOk:(BOOL)ok
    tailDirectLeaseId:(uint64_t)lease;
@end
@implementation NMV2CommandBuffer
- (void)submit:(uint64_t)submittedFence device:(Device *)st {
    const BOOL nxDeferredWriter=YES,hasAnyPresent=NO,allSubmittedFencesRetired=YES,tailCommitOk=YES;
    const int32_t commitRc=NM_V2_OK;
    const uint64_t sharedWaitDeadlineNs=999,tailDirectLeaseId=submittedFence+500;
    const auto remainingWaitNs=[](){return 999ULL;};
    List *coalescedFollowers=nil,*_scheduledHandlers=nil,*_pendingEventSignals=nil,*_presentedDrawables=nil;
    std::vector<unsigned> _completedHandlers,_scheduledPresentTokens;
    issued=YES;
    @BLOCK@
    assert(!_directWaitState && !_directWaitFence && !done);
}
- (void)_completeWithWaitCode:(int32_t)rc fenceRetired:(BOOL)retired deviceState:(Device *)st
    tailShadowSyncs:(List *)sync tailReservationsHeld:(BOOL)held tailCommitOk:(BOOL)ok
    tailDirectLeaseId:(uint64_t)lease {
    assert(issued && !done && st && !sync && !held && ok && waits==completions+1);
    assert(lease==551+completions && retired==(rc==NM_V2_OK));
    assert(rc==(completions==1 ? NM_V2_ERR_TIMEOUT : completions==2 ? -8 : NM_V2_OK));
    quarantined=!retired;done=YES;++completions;
}
@end
int main(){
    setenv("NM_V2_DIRECT_WAIT","1",1);
    Device *st=[Device new];st->_dev=st;
    NMV2CommandBuffer *items[4];
    for(unsigned i=0;i<4;++i){
        items[i]=[NMV2CommandBuffer new];
        [items[i] submit:i+51 device:st];
        assert(!waits && !completions && fifo.size()==i+1);
    }
    for(unsigned i=0;i<4;++i){
        fifo[i]();_Block_release(fifo[i]);
        assert(completions==i+1 && items[i]->done && items[i]->quarantined==(i==1 || i==2));
        for(unsigned j=i+1;j<4;++j)assert(!items[j]->done);
    }
}
'''


class WriterTrial(unittest.TestCase):
    def test_default_and_compact_excluded(self):
        self.assertNotIn(PATCH.name, (PATCH.parents[1]/'series').read_text())
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/'invalid'
            result = subprocess.run([sys.executable, '-B', STAGE, '--repo', tmp, '--out', out,
                                     '--compact-seeds', '--defer-direct-writer'], capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn(b'not allowed', result.stderr)
            self.assertFalse(out.exists())

    def test_gate_matrix(self):
        compiler = shutil.which('clang++') or shutil.which('g++')
        if not compiler:
            self.skipTest('requires a C++ compiler')
        source = '\n'.join(line[1:] for line in PATCH.read_text().splitlines()
                           if line.startswith('+') and not line.startswith('+++'))
        helper = between(source, 'static inline bool nx_single_direct_writer', '\n}') + '\n}'
        helper += '\n' + between(source, 'static inline bool nx_capture_sync_disabled', '\n}') + '\n}'
        gate = between(source, 'if (nxDrain && !runInline)', '    // Retire these writers')
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'gates.exe'
            subprocess.run([compiler, '-std=c++17', '-O2', '-Wall', '-Werror', '-x', 'c++', '-', '-o', exe],
                           input=GATES.replace('@HELPER@', helper).replace('@GATE@', gate),
                           text=True, check=True, timeout=60)
            for value, args in [('', []), ('0', []), ('1', ['disabled'])]:
                subprocess.run([exe, *args], env=dict(os.environ, NATIVE_METAL_DISABLE_CAPTURE_SYNC=value),
                               check=True, timeout=10)

    @unittest.skipUnless(TRIAL, 'set NX769J_NATIVE_WRITER_TRIAL to staged trial/NativeMetal')
    def test_series_and_boundaries(self):
        source = (Path(TRIAL)/MM).read_bytes().replace(b'\r\n', b'\n')
        report = json.loads((Path(TRIAL).parent/'sources.json').read_bytes())
        self.assertFalse(report['compact_seeds'])
        self.assertTrue(report['defer_direct_writer'])
        self.assertEqual(len(report['series']), 10)
        self.assertEqual(report['series'][PATCH.name],
                         hashlib.sha256(PATCH.read_bytes().replace(b'\r\n', b'\n')).hexdigest())
        self.assertEqual(report['outputs'][MM.as_posix()], hashlib.sha256(source).hexdigest())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/MM).parent.mkdir(parents=True)
            (root/MM).write_bytes(source)
            subprocess.run(['git', '-c', 'core.autocrlf=false', 'apply', '--no-index', '-R', '-'],
                           input=PATCH.read_bytes().replace(b'\r\n', b'\n'), cwd=root, check=True)
            self.assertEqual(hashlib.sha256((root/MM).read_bytes()).hexdigest(), CONTROL)
        text = source.decode()
        markers = ('const uint64_t nxDrain = nx_drain_writer(', 'if (nxDrain && !runInline)',
                   '[self _scheduleSubmitDrainLocked];', 'while (_finishedSubmitSeq < nxDrain)')
        pos = 0
        for marker in markers:
            pos = text.index(marker, pos) + len(marker)
        self.assertIn('gpuSubmittedOnly:YES', text)
        self.assertIn('!cb->_nxSurfaceWriter && !cb->_nxConversionOnly', text)
        submit = text[text.index('- (void)_executeCommitOnSubmitQueueWithCoalesced:', pos):]
        markers = ('_commitBatchWithDirectLease:tailDirectLeaseId', '_fenceValue = submittedFence',
                   'nm_v2_wait_fence(st->_dev, capFence', 'nxIssuedWriter = _nxQueuedWriter',
                   '_markScheduledHandlersDoneWithQueue:', 'const BOOL nxDeferredWriter',
                   'if (needSyncRetire)', 'if (!nxDeferredWriter && sDirectWaitEnabled')
        pos = 0
        for marker in markers:
            pos = submit.index(marker, pos) + len(marker)
        complete = between(text, '- (void)_completeWithWaitCode:(int32_t)wrc\n                 fenceRetired:',
                           '- (void)_executeCommitOnSubmitQueue {')
        self.assertLess(complete.rindex('_retireOrDeferDirectLease:tailDirectLeaseId'),
                        complete.rindex('_finishCommittedShadowWrites:committedWrites'))
        self.assertLess(complete.rindex('_finishCommittedShadowWrites:committedWrites'),
                        complete.rindex('[self _markCompletionStatePublished]'))

    @unittest.skipUnless(TRIAL, 'set NX769J_NATIVE_WRITER_TRIAL to staged trial/NativeMetal')
    def test_deferred_completion_block(self):
        cc, gcc = shutil.which('clang++'), shutil.which('gcc')
        if not cc or not gcc:
            self.skipTest('requires host Clang and GNU Objective-C')
        include = Path(subprocess.check_output([gcc, '-print-file-name=include'], text=True).strip())
        if not (include/'objc/runtime.h').is_file():
            self.skipTest('requires GNU Objective-C headers')
        blocks = Path(os.getenv('NX769J_BLOCKS_DIR', '/opt/unixnu-linux/CommandLineTools/usr/libdispatch/lib'))
        if not (blocks/'libBlocksRuntime.so').is_file():
            self.skipTest('set NX769J_BLOCKS_DIR to the host Blocks runtime directory')
        source = (Path(TRIAL)/MM).read_text(encoding='utf-8')
        snippet = between(source, 'static const BOOL sDirectWaitEnabled',
                          '\n        } else {\n            const int32_t wrc = nm_v2_wait_fence')
        with tempfile.TemporaryDirectory() as tmp:
            path, exe = Path(tmp)/'writer.mm', Path(tmp)/'writer'
            path.write_text(COMPLETION.replace('@BLOCK@', snippet), encoding='utf-8')
            subprocess.run([cc, '-std=c++20', '-fblocks', '-Wall', '-Werror', '-O2', '-UNDEBUG', '-I', include,
                            path, '-lobjc', '-L', blocks, '-Wl,-rpath,'+str(blocks), '-lBlocksRuntime', '-o', exe],
                           check=True, timeout=60)
            subprocess.run([exe], cwd=tmp, check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
