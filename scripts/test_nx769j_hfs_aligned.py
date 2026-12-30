"""Host-only comparison of aligned physical HFSX transfers.

Compare both builds of the production transfer routine with the selected
ShengUfs driver. Exercise the aligned build through the BSD strategy.
No real device, partition, disk image or persistent build output is used.
"""
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
STORAGE = ROOT/'package/storage'
BUILD = runpy.run_path(str(ROOT/'scripts/build-nx769j-sheng-ufs.py'))
CXX = os.environ.get('CXX') or shutil.which('c++')
ALIGNED = '-DNX769J_HFS_ALIGNED=1'


PRELUDE = r'''
#include "Bridge.h"
#include "Nx769jResidentUfs.h"
#include "Nx769jUfsShutdown.h"
#include <array>
#include <vector>
static nx_ufs::Policy nxPolicy;
constexpr unsigned kIOReturnNotPermitted=0xe00002e2;
#include "RootCommands.h"
#define IOLog(...) ((void)0)
static unsigned stageCopies;
static size_t stageBytes;
static void *stage_copy(void *d,const void *s,size_t n) {
    ++stageCopies;
    stageBytes+=n;
    return memcpy(d,s,n);
}
#define memcpy stage_copy
'''

CONTROLLER = r'''
#undef memcpy
enum Fault { OK, BUSY, FULL, TAG, CHECK, RESIDUAL, OCS, TIMEOUT, FATAL, DENIED, BAD_ROOT, CLOSED, PRD };
static constexpr size_t page=4096, length=66*page;
alignas(4096) static uint8_t dma[kDmaBytes], list[4096], scratch[kDataMax];
alignas(4096) static uint8_t caller[length+page*2];
static uint8_t media[length];
static uint64_t origin,now;
static uint32_t doorbell,failAt;
static Fault fault;
using Command=std::array<uint8_t,32>;
static std::vector<Command> commands;
static uint64_t hardware(unsigned op,uint64_t at,uint64_t value,void *bytes) {
    if (op==4) return now;
    if (op==5) { now+=value+20000; return 0; }
    if (op==2 || op==3) {
        assert(at>=gHost.phys && at-gHost.phys+value<=sizeof(dma));
        assert(bytes==memory+(at-gHost.phys));
        uint8_t *device=dma+(at-gHost.phys);
        if (op==2) memcpy(device,bytes,value); else memcpy(bytes,device,value);
        return 0;
    }
    if (at==0x20) {
        if (op==1) { assert(value==1); return 0; }
        assert(op==0);
        return fault==FATAL && commands.size()==failAt ? kUfsFatalStatus : 0;
    }
    assert(at==0x58);
    auto slot=ufsSlot(0);
    uint8_t *c=dma+ufsSlotUcdOffset(0);
    uint8_t *entry=gListUncached ? slot.utrd : dma+ufsSlotUtrdOffset(0);
    if (op==1) {
        assert(value==slot.bit && !doorbell && gOutstanding==value && gSlotsBusy==1);
        const bool wr=c[16]==0x2a;
        uint32_t n=loadBe32(c+12),lba=loadBe32(c+18);
        assert(nxPolicy.allows(c,wr ? 1 : 2,n,slot.entry));
        assert(n && n<=kDataMax && lba>=NX_HFS_FIRST && lba+n/page<=NX_HFS_FIRST+NX_HFS_BLOCKS);
        assert(wr ? (c[17]==8 && nxPolicy.writeCount==n/page && nxPolicy.writeLba==lba)
                  : (c[16]==0x28 && !nxPolicy.writeCount));
        uint64_t ucd=0,data=0;
        uint32_t prds=0,bytesMinusOne=0;
        memcpy(&ucd,entry+16,8); memcpy(&data,c+kPrdtOffset,8);
        memcpy(&prds,entry+28,4); memcpy(&bytesMinusOne,c+kPrdtOffset+12,4);
        assert(ucd==slot.ucdPhys && data==slot.dataPhys && entry[8]==15);
        assert((prds&0xffff)==1 && bytesMinusOne+1==n);
        Command cmd;
        memcpy(cmd.data(),c,cmd.size()); commands.push_back(cmd);
        doorbell=slot.bit;
        return 0;
    }
    assert(op==0);
    if (!doorbell) return 0;
    const Fault injected=commands.size()==failAt ? fault : OK;
    if (injected==TIMEOUT || injected==FATAL) return doorbell;
    auto *rsp=c+kRspOffset;
    rsp[0]=0x21; rsp[3]=slot.entry+(injected==TAG);
    if (injected==BUSY) rsp[7]=8;
    if (injected==FULL) rsp[7]=0x28;
    if (injected==CHECK) rsp[7]=2;
    if (injected==RESIDUAL) rsp[15]=1;
    entry[8]=injected==OCS ? 3 : 0;
    const size_t pos=(loadBe32(c+18)-NX_HFS_FIRST-origin)*page;
    const uint32_t n=loadBe32(c+12);
    assert(pos+n<=length);
    auto *data=dma+ufsSlotDataOffset(0);
    if (c[16]==0x28) {
        /* Poison the entire failed transfer before completion. */
        if (injected==OK) memcpy(data,media+pos,n); else memset(data,0xf4,n);
    } else if (injected==OK) {
        memcpy(media+pos,data,n);
    }
    doorbell=0;
    return 0;
}
struct Result {
    std::vector<uint8_t> callerBytes,mediaBytes;
    std::vector<Command> requests;
    uint32_t state,pending,freeSlots;
    size_t done,copies,copied;
    int sync,drain;
};
static Result run(bool aligned,bool wc,bool wr,size_t bytes,unsigned skew,unsigned shift,Fault f,
                  unsigned at,bool last,bool zeroCopy) {
    memset(memory,0,sizeof(memory)); memset(dma,0,sizeof(dma)); memset(list,0,sizeof(list));
    memset(scratch,0xe2,sizeof(scratch)); memset(caller,0xa5,sizeof(caller));
    auto *p=caller+page+shift;
    for (size_t i=0;i<length;i++) media[i]=uint8_t(i*31+i/page);
    if (wr) for (size_t i=0;i<bytes;i++) p[i]=uint8_t(i*13+i/page+1);
    std::vector<uint8_t> initial(caller,caller+sizeof(caller)),original(media,media+length);
    callback=hardware;
    gHost={memory,0x800000000ULL,true,false,0,nullptr,kDmaBytes};
    gOutstanding=0; gSlotsBusy=0; gSlotsPeak=0; gHostPanic=false;
    native_ufs_set_zero_copy(zeroCopy);
    reachable=!zeroCopy || f==PRD;
    gSlotWaitHead=nullptr; gSlotWaitTail=nullptr; gDirectCommands=0; gStagedCommands=0;
    gStoreOpen=gLogOpen=false;
    hostSlotGeometryRegionA(8);
    if (wc) {
        memset(gEntrySlot,-1,sizeof(gEntrySlot));
        gListUncached=true;
        for (unsigned i=0;i<8;++i)
            hostSlotGeometry(i,list+32*i,i,memory+ufsSlotUcdOffset(i),gHost.phys+ufsSlotUcdOffset(i),
                             memory+ufsSlotDataOffset(i),gHost.phys+ufsSlotDataOffset(i));
    }
    hostSlotsInit(8,reinterpret_cast<IOLock *>(memory));
    if (f!=CLOSED) assert(hostStoreOpen(NX_HFS_FIRST,NX_HFS_BLOCKS));
    nxHostOnline=true; nxShutdownState=0; nxStage=scratch;
    nxPolicy={}; nxPolicy.rootBlocks=f==BAD_ROOT ? nx_ufs::RootLimit+1 : 1000;
    nxPolicy.hfs=nxPolicy.probeData=true; nxPolicy.writable=f!=DENIED;
    nx_shutdown_admit_locked();
    origin=last ? NX_HFS_BLOCKS-1 : 17;
    doorbell=0; now=10; fault=f; failAt=at;
    commands.clear();stageCopies=0;stageBytes=0;
    assert(nx769j_owner_synchronize());
    const auto transfer=aligned ? nx769j_owner_transfer_bytes : baseline_transfer;
    size_t done=transfer(origin*page+skew,bytes,p,wr);
    assert(!nxPolicy.writeCount && !nxPolicy.writeLba);
    if (fault==PRD) {
        // The upstream setter is still linked. A reachable stage must be
        // rejected at hostIssue before ringing a doorbell or touching media.
        assert(gDirectCommands==1 && !gStagedCommands && !done && commands.empty());
        assert(!gOutstanding && !doorbell && nxPolicy.failed);
    } else assert(!gDirectCommands);
    assert(done<=bytes && !memcmp(caller,initial.data(),page+shift));
    assert(!memcmp(p+done,initial.data()+page+shift+done,sizeof(caller)-page-shift-done));
    if (wr) {
        assert(!memcmp(caller,initial.data(),sizeof(caller)));
        memcpy(original.data()+skew,p,done);
    } else assert(!memcmp(p,media+skew,done));
    assert(!memcmp(media,original.data(),length));
    if (fault==TIMEOUT || fault==FATAL) {
        assert(gHost.poisoned && !gHost.ready && gOutstanding && doorbell==gOutstanding);
        assert(!transfer(0,page,p,!wr) && commands.size()==failAt);
        if (fault==TIMEOUT) {
            // The fake monotonic clock advances 20002 us on every poll.
            // A stalled command outlasts the driver's 5 s final stop budget.
            const uint64_t timeout=wr ? 15000000 : 10000000;
            assert(now-10>=timeout && now-10<timeout+20002);
        }
    }
    const int sync=nx769j_owner_synchronize();
    const int drain=nx769j_ufs_drain();
    return {{caller,caller+sizeof(caller)},{media,media+length},commands,
            nx769j_ufs_shutdown_state(),gOutstanding,gSlotFree,done,stageCopies,stageBytes,sync,drain};
}
static unsigned cases;
static uint64_t removed;
static void compare(bool wc,bool wr,size_t bytes,unsigned skew=0,unsigned shift=0,
                    Fault f=OK,unsigned at=1,bool last=false,bool zeroCopy=false) {
    auto a=run(false,wc,wr,bytes,skew,shift,f,at,last,zeroCopy);
    auto b=run(true,wc,wr,bytes,skew,shift,f,at,last,zeroCopy);
    assert(a.callerBytes==b.callerBytes && a.mediaBytes==b.mediaBytes && a.requests==b.requests);
    assert(a.state==b.state && a.pending==b.pending && a.freeSlots==b.freeSlots);
    assert(a.done==b.done && a.sync==b.sync && a.drain==b.drain);
    if (skew || shift || bytes%page || zeroCopy) {
        assert(a.copies==b.copies && a.copied==b.copied);
        if (b.done) assert(b.copied>=b.done);
    }
    else assert(!b.copies && !b.copied);
    if (f==OK && bytes && (!last || bytes==page)) {
        assert(b.done==bytes && b.sync && b.drain);
        assert(bool(b.state&NX_UFS_PERSIST_ELIGIBLE)==wr);
        if (!skew && !shift && !(bytes%page) && !zeroCopy) {
            assert(a.copied==bytes);
            removed+=a.copied;
        }
    } else if (f==BUSY || f==FULL) {
        assert(b.done==bytes && b.requests.size()==4 && b.requests[at-1]==b.requests[at]);
    } else if (f>=TAG && f<=FATAL) {
        assert(b.done==(at-1)*kDataMax && !b.sync && !(b.state&NX_UFS_PERSIST_ELIGIBLE));
        assert((b.state&NX_UFS_TRANSFER_ERROR) && (b.state&NX_UFS_SESSION_ERROR));
    } else if (f==PRD) {
        assert(!b.sync && !(b.state&NX_UFS_PERSIST_ELIGIBLE));
        assert((b.state&NX_UFS_TRANSFER_ERROR) && (b.state&NX_UFS_SESSION_ERROR));
    } else assert(!b.done && b.requests.empty());
    ++cases;
}
int main() {
    for (bool wc : {false,true}) for (bool wr : {false,true}) {
        for (unsigned n : {0,1,2,31,32,33,64,65}) compare(wc,wr,n*page);
        compare(wc,wr,page,0,0,OK,1,true);
        compare(wc,wr,2*page,0,0,OK,1,true);
        compare(wc,wr,page,0,0,BAD_ROOT);
        compare(wc,wr,32*page,0,0,OK,1,false,true);
        compare(wc,wr,32*page,0,0,PRD,1,false,true);
        compare(wc,wr,33*page,0,1);
        compare(wc,wr,33*page,17);
        compare(wc,wr,33*page-7);
        compare(wc,wr,33*page-7,19,5);
        for (auto f : {BUSY,FULL,TAG,CHECK,RESIDUAL,OCS,TIMEOUT,FATAL})
            for (unsigned at : {1,2,3}) compare(wc,wr,65*page,0,0,f,at);
        if (wr) {
            compare(wc,wr,page,0,0,CLOSED);
            compare(wc,wr,page,0,0,DENIED);
        }
    }
    printf("PASS %u transfer comparisons, %llu staged bytes eliminated on aligned successes\n",
           cases,(unsigned long long)removed);
}
'''


STOP_DEADLINE = r'''
#include "Nx769jUfsAdapter.h"
extern "C" int nx769j_pack_storage_quiesce(void *,unsigned,uint64_t);
extern "C" int nx769j_resident_publish() { abort(); }
extern "C" int nx769j_resident_read(uint64_t,unsigned,void *) { abort(); }
static std::atomic<uint64_t> millis;
static bool released;
static int ready(void *,unsigned,uint64_t) { return 1; }
static int release_memory(void *,unsigned,uint64_t) { released=true; return 1; }
static uint64_t clock_ms(void *) { return millis.load(); }

int main() {
    const nx_driver_definition defs[]={{"memory",0,0},{"storage",1,0}};
    const nx_driver_ops ops[]={{ready,release_memory,nullptr},{ready,nx769j_pack_storage_quiesce,nullptr}};
    for (unsigned elapsed : {0,1,4999,5000,10000,15000}) {
        // Start with a healthy physical volume and a waiting storage stop.
        // At 1 ms the service acknowledgement is stale. At 10 and 15 s
        // the simulated read or write times out with DMA still pending.
        reset();
        storeOpen=nxPolicy.hfs=true;
        owner_mode=3;
        disk_bytes[2]=NX_HFS_BYTES;
        nx769j_resident_page.request=1;
        nx769j_resident_page.answer=elapsed==1 ? 0 : 1;
        nx_driver_manager manager{};
        millis=0;
        released=false;
        assert(nx_driver_manager_init(&manager,defs,ops,2,{clock_ms,nullptr,nullptr})==NX_DRIVER_OK);
        assert(nx_driver_start(&manager,2,5000)==NX_DRIVER_OK && manager.ready==3);
        lck_mtx_lock(&nx_disk_lock);
        nx_shutdown_admit_locked();
        const unsigned attempts=lockAttempts;
        nx_driver_result result=NX_DRIVER_INVALID;
        std::thread stop([&] { result=nx_driver_stop(&manager,5000); });
        while (lockAttempts==attempts) std::this_thread::yield();
        assert(nx769j_owner_transfer_bytes(4096,4096,payload,1)==4096);
        if (elapsed>=10000) {
            gHost.poisoned=true;
            gHost.ready=false;
            doorbell=gOutstanding=1;
            nxPolicy.finish(false);
            nx_shutdown_note_locked(NX_UFS_TRANSFER_ERROR,NX_UFS_SYNC_OK);
        }
        millis=elapsed;
        lck_mtx_unlock(&nx_disk_lock);
        stop.join();
        const uint32_t state=nx769j_ufs_shutdown_state();
        assert((state&NX_UFS_DRAIN_DONE) && disk_stopped && !locked);
        if (elapsed>=10000) {
            assert((state&NX_UFS_HW_ERROR) && !(state&(NX_UFS_DRAIN_OK|NX_UFS_PERSIST_ELIGIBLE)));
        } else assert(state==0x1e5b);
        if (elapsed==0 || elapsed==4999) {
            assert(result==NX_DRIVER_OK && released && !manager.dirty && !manager.active);
        } else {
            assert(result==NX_DRIVER_DIRTY && !released && manager.dirty==2 && manager.active==3);
        }
    }
    puts("PASS 6 queued storage stops through the pack adapter and driver manager");
}
'''


def compile_test(work, name, *extra):
    exe = work/name
    subprocess.run([CXX, '-std=c++20', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-Wno-unused-parameter', '-Wno-unused-function', '-Wno-unused-variable',
                    '-DNX769J_HFS_16G=1', ALIGNED, '-pthread', '-I', work, '-I', STORAGE,
                    *extra, *shlex.split(os.environ.get('CXXFLAGS', '')), '-UNDEBUG',
                    work/(name+'.cpp'), '-o', exe], check=True, timeout=60)
    return exe


class AlignedBuild(unittest.TestCase):
    def test_selection(self):
        select = BUILD['hfs_aligned_enabled']
        self.assertFalse(select({}, 'arm64', '17.0'))
        env = dict(UNIXNU_IPSW_BUILD='24A446', XNU_RESIDENT_IO='1', NX769J_HFS_16G='1')
        self.assertFalse(select(env, 'arm64e', '27.0'))
        env['NX769J_HFS_ALIGNED'] = '1'
        self.assertTrue(select(env, 'arm64e', '27.0'))
        for key, value in (('NX769J_HFS_ALIGNED', '2'), ('UNIXNU_IPSW_BUILD', 'other'),
                           ('XNU_RESIDENT_IO', '0'), ('NX769J_HFS_16G', '0'),
                           ('NX769J_HFS_SHADOW', '1'), ('NX769J_HFS_SHADOW_GROW', '1'),
                           ('NX769J_HFS_SHADOW_PACK', '1')):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'NX769J_HFS_ALIGNED'):
                select({**env, key: value}, 'arm64e', '27.0')
        for arch, ios in (('arm64', '27.0'), ('arm64e', '26.0')):
            with self.assertRaisesRegex(ValueError, 'NX769J_HFS_ALIGNED'):
                select(env, arch, ios)


@unittest.skipUnless(CXX, 'C++20 compiler required')
class AlignedHfs(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('SHENG_UFS_SOURCE'), 'set SHENG_UFS_SOURCE to the selected ShengUfs')
    def test_dma(self):
        source = Path(os.environ['SHENG_UFS_SOURCE']).resolve()
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            staged = BUILD['resident_source'](BUILD['stage_source'](source, work).read_text())
            setter, = (line for line in staged.splitlines() if 'void native_ufs_set_zero_copy (' in line)
            commands = work/'RootCommands.h'
            commands.write_text(BUILD['resident_commands'](commands.read_text()))
            bridge = (source/'tests/RootCommandsBridge.cpp').read_text().split('#include "../RootCommands.h"')[0]
            bridge = bridge.replace('void *lock; };', 'void *lock; uint32_t dmaBytes; };')
            bridge = bridge.replace('static uint64_t hostDmaAddress(const void *) { return 0; }',
                                    'static bool reachable;\nstatic uint64_t hostDmaAddress(const void *p) { '
                                    'return reachable ? 0x40000000ULL+(uintptr_t(p)&0xfffff) : 0; }')
            (work/'Bridge.h').write_text(bridge.replace('#include "../', '#include "'))
            code = (STORAGE/'Nx769jResidentDirect.inc').read_text()
            # Recompile just the transfer entry point with the option off.
            # The command implementation and the DMA model are shared.
            entry = code[code.index('extern "C" size_t nx769j_owner_transfer_bytes('):
                         code.index('extern "C" int nx769j_owner_transfer(')]
            source_code = (code[:code.index('extern "C" int nx769j_resident_hfs_check(')] +
                           code[code.index('namespace {\nstruct OwnerTransfer'):code.index('extern "C" int nx769j_owner_prepare(void);')] +
                           code[code.index('extern "C" int nx769j_ufs_drain(void) {'):code.index('extern "C" int nx769j_owner_validate_apfs(void);')] +
                           '#undef NX769J_HFS_ALIGNED\n#define nx769j_owner_transfer_bytes baseline_transfer\n' +
                           entry + '#undef nx769j_owner_transfer_bytes\n')
            (work/'dma.cpp').write_text(PRELUDE + setter + '\n' + source_code + CONTROLLER)
            subprocess.run([compile_test(work, 'dma', '-I', source)], check=True, timeout=30)

    @staticmethod
    def strategy_fixture(work):
        (work/'sys').mkdir()
        for name in ('buf.h', 'disk.h'):
            (work/'sys'/name).touch()
        strategy = (ROOT/'package/tests/Nx769jResidentFlush.cpp').read_text()
        return strategy.replace('static uint8_t scratch[kDataMax], payload[',
                                'alignas(4096) static uint8_t scratch[kDataMax], payload[')

    def test_stop_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            strategy = self.strategy_fixture(work).split('static void shutdown_cases()')[0]
            strategy = strategy.replace('static struct nx_resident_page nx769j_resident_page;',
                                        'extern "C" { struct nx_resident_page nx769j_resident_page; }')
            (work/'stop.cpp').write_text(strategy + STOP_DEADLINE)
            exe = compile_test(work, 'stop', '-DNX769J_PACK_MODULE=1', '-DNX769J_RESIDENT_IO=1',
                               '-Wno-missing-field-initializers', STORAGE/'Nx769jUfsAdapter.cpp')
            subprocess.run([exe], check=True, timeout=25)

    def test_strategy_and_shutdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work/'strategy.cpp').write_text(self.strategy_fixture(work))
            exe = compile_test(work, 'strategy')
            env = {k: v for k, v in os.environ.items() if not k.startswith('NX769J_')}
            strategy = subprocess.check_output([exe], env=env, text=True, timeout=25)
            self.assertIn('PASS 16 GiB HFSX admission, command bounds, strategy and fail-closed errors', strategy)
            report = subprocess.check_output([exe], env={**env,'NX769J_TEST_STOP':'1'},text=True,timeout=25)
            self.assertIn('PASS 14 shutdown cases, 18 skipped fences and a queued stop', report)


if __name__ == '__main__':
    unittest.main()
