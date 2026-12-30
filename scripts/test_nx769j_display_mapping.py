"""Exercise the staged Resident presenter with simulated mapping failures."""
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest

BUILDER = Path(__file__).with_name('build-nx769j-native-display.py')

MOCK = r"""
#include <cstdint>
#include <cassert>
using IOReturn = int;
using task_t = int;
using wait_result_t = int;
enum { kIOReturnSuccess, kIOReturnNoMemory, kIOReturnAborted, kIOReturnNotReady,
       kIOReturnTimeout, kIOReturnBadArgument, kIOReturnUnsupported, kIOMapAnywhere,
       kMillisecondScale, THREAD_ABORTSAFE, THREAD_TIMED_OUT, THREAD_AWAKENED, THREAD_INTERRUPTED };
static bool locked;
void IOLockLock(int) { assert(!locked); locked=true; }
void IOLockUnlock(int) { assert(locked); locked=false; }
int IOLockSleepDeadline(int,void *,uint64_t,int) { return THREAD_TIMED_OUT; }
void clock_interval_to_deadline(unsigned,int,uint64_t *t) { *t=123; }
uint64_t mach_absolute_time() { return 5; }
void absolutetime_to_nanoseconds(uint64_t t,uint64_t *out) { *out=t; }
int proc_selfpid() { return 42; }
unsigned native_gop_wait_ring_count, native_gop_wait_reasons[4];
uint64_t native_gop_wait_ring[64][3], native_gop_wait_stats[7];
unsigned native_gop_gpu_failures, native_gop_gpu_completions, native_gop_gpu_abandoned;
int taskRefs, replies, lastStatus;
void task_reference(int) { ++taskRefs; }
void task_deallocate(int) { assert(taskRefs>0); --taskRefs; }
void native_legacy_gpu_complete(void *, int status) {
    assert(!locked); ++replies; lastStatus=status;
}
struct Ref {
    int refs=0;
    void retain() { ++refs; }
    void release() { assert(refs>0); --refs; }
    unsigned getLength() { return 4096; }
};
#define OSSafeReleaseNULL(p) do { if (p) { (p)->release(); (p)=nullptr; } } while (0)
struct IOMemoryMap : Ref { unsigned va=0; unsigned getVirtualAddress(){ return va; } };
struct IOMemoryDescriptor : Ref {
    IOMemoryMap *map=nullptr;
    void (*hook)()=nullptr;
    IOMemoryMap *createMappingInTask(int,int,int) {
        if (hook) hook();
        if (map) map->retain();
        return map;
    }
};
struct NGPSwap { uint64_t sequence,address,bytes,stride,width,height,format,reserved; };
struct NativeGOPPresenter {
    int gate=1;
    bool gpuMode=true, gpuClient=true, online=true;
"""

CASES = r"""
NativeGOPPresenter p;
IOMemoryDescriptor mem;
void offer(unsigned n) {
    assert(!p.swap.offered);
    mem.retain();
    p.swap={true,false,n,&p,&mem,nullptr,4,1,1,1};
}
void replace() { p.abandonSwap(); offer(4); }
int main() {
    NGPSwap out{};
    IOMemoryMap map;
    assert(p.waitSwap(1,10,&out)==kIOReturnTimeout && replies==0);
    offer(1);
    assert(p.waitSwap(1,10,&out)==kIOReturnNoMemory);
    assert(!p.swap.offered && !mem.refs && replies==1 && lastStatus==kIOReturnNoMemory);
    mem.map=&map;
    offer(2);
    assert(p.waitSwap(1,10,&out)==kIOReturnNoMemory);
    assert(!mem.refs && !map.refs && native_gop_gpu_failures==2 && replies==2);
    offer(3);
    map.va=1;
    mem.hook=replace;
    assert(p.waitSwap(1,10,&out)==kIOReturnAborted);
    assert(!map.refs && !taskRefs && mem.refs==1 && replies==3);
    assert(p.swap.sequence==4 && !p.swap.delivered);
    mem.hook=nullptr;
    assert(!p.waitSwap(1,10,&out) && out.sequence==4);
    assert(p.waitSwap(1,10,&out)==kIOReturnTimeout && replies==3);
    assert(p.completeSwap(3,1)==kIOReturnBadArgument && replies==3);
    assert(!p.completeSwap(4,0) && replies==4 && lastStatus==0);
    assert(mem.refs==1 && map.refs==1 && taskRefs==1);
    p.abandonSwap();
    assert(!mem.refs && !map.refs && !taskRefs && !locked && replies==4);
}
"""


COMPLETION = r"""
static bool disabled;
static void nx769j_gc_disable() { disabled=true; }
#define IOLog(...) ((void)0)
enum { kIOReturnBusy=23, kIOMapWriteCombineCache=32 };
static void *compositor=&disabled;
static void *current_task() { return compositor; }
static constexpr unsigned frameBytes=4464u*2480u;
static constexpr unsigned allocation=(frameBytes+4095u)&~4095u;
static void (*duringMap)();
struct IODeviceMemory : Ref {
    static IODeviceMemory *withRange(uint64_t,unsigned) {
        static IODeviceMemory memory;
        assert(!memory.refs);
        memory.retain();
        return &memory;
    }
    IOMemoryMap *createMappingInTask(int,int,int) {
        assert(duringMap);
        duringMap();
        return nullptr;
    }
};
@LEASE@
// Stop an active check immediately after its reservation load. While it
// sleeps the display retires the slot and a staging-only swap is issued.
static bool crossFrame;
static unsigned loadField(unsigned *field,int order) {
    const auto old=__atomic_load_n(field,order);
    if (field==&reservedSlot && crossFrame) {
        crossFrame=false;
        issuedSequence=0;
        askedSlot=reservedSlot=0;
        issuedSequence=302;
    }
    return old;
}
template<class T> static T loadField(T *field,int order) {
    return __atomic_load_n(field,order);
}
#define __atomic_load_n loadField
@ACTIVE@
#undef __atomic_load_n
static NativeGOPPresenter *gHandoff;
static int expectStatus;
static unsigned expectSlot, expectOff, expectReservation, seen;
static uint64_t seqInFlight, pa, va;
static bool writerActive() {
    uint64_t imported=0;
    bool active=nx769j_gc_pa_active(pa);
    assert(nx769j_gc_lease_pa(current_task(),va,allocation,&imported)==active);
    if (active) assert(imported==pa);
    return active;
}
void native_legacy_gpu_complete(void *, int status) {
    assert(!locked && !gHandoff->swap.offered && status==expectStatus);
    assert(completedSlot==expectSlot && directOff==expectOff);
    assert(!writerActive() && !issuedSequence && reservedSlot==expectReservation && !slotBusy);
    SlotMapping again{};
    assert(leaseSlot(1,seqInFlight,&again)==kIOReturnNotReady);
    assert(!again.address);
    ++seen;
    // The awakened consumer can release the slot before dispatch returns.
    if (expectReservation) {
        assert(!nx769j_gc_reserve(0));
        assert(nx769j_gc_release_slot()==int(expectSlot)-1);
    }
    assert(!writerActive());
}
static void commitSlot(unsigned *field, unsigned value, int order) {
    assert(locked && gHandoff->swap.offered && gHandoff->swap.delivered);
    assert(gHandoff->swap.sequence==seqInFlight && order==__ATOMIC_RELEASE);
    assert(field==&completedSlot || field==&directOff || field==&slotBusy);
    if (field!=&slotBusy) assert(!writerActive() && !issuedSequence);
    __atomic_store_n(field,value,order);
}
[[maybe_unused]] static void commitSlot(uint64_t *field, uint64_t value, int order) {
    assert(locked && gHandoff->swap.offered && gHandoff->swap.delivered);
    assert(field==&issuedSequence && *field==seqInFlight && !value && order==__ATOMIC_RELEASE);
    __atomic_store_n(field,value,order);
}
#define __atomic_store_n commitSlot
@HELPER@
#undef __atomic_store_n
@HANDOFF@
static int submit(uint64_t seq, uint32_t status, size_t outSize=0) {
    const unsigned op=NGP_METHOD_COMPLETE_SWAP;
    task_t task=1;
    NGPComplete record{};
    record.sequence=seq;
    record.status=status;
    const void *in=&record;
    size_t inSize=sizeof(record);
    void *out=nullptr;
#define nx769j_gop_dispatch NativeGOPPresenter::handoffCall
@WIRE@
    if (!result && seq) assert((int)q.status==expectStatus);
    return result;
}
int main() {
    NativeGOPPresenter presenter;
    gHandoff=&presenter;
    IOMemoryDescriptor memory;
    constexpr unsigned tagged=0x4e580100;
    for (unsigned key=1; key<=3; ++key) {
        const unsigned tag=tagged+key-1;
        for (unsigned fallback=0; fallback<3; ++fallback) {
            unsigned before=seen;
            uint64_t seq=100+before;
            directOff=0;
            assert(nx769j_gc_reserve(key-1));
            seqInFlight=issuedSequence=seq;
            pa=slotBase+(key-1)*slotStep;
            va=slotVA[key-1]=0x10000000u+(key-1)*slotStep;
            IOMemoryMap cached{};
            views[key-1]=&cached;
            SlotMapping grant{};
            assert(leaseSlot(1,seq,&grant)==kIOReturnSuccess);
            assert(grant.slot==key-1 && grant.address==va && grant.bytes==allocation);
            assert(writerActive());
            memory.retain();
            presenter.swap={true,false,seq,&presenter,&memory,nullptr,4,1,1,1};
            auto reject = [&](uint64_t n, unsigned value, size_t bytes=0) {
                unsigned asked=askedSlot,reserved=reservedSlot;
                uint64_t issued=issuedSequence;
                assert(submit(n,value,bytes)!=kIOReturnSuccess);
                assert(!locked && !completedSlot && !directOff && !disabled && seen==before);
                assert(memory.refs==1 && presenter.swap.offered && askedSlot==asked &&
                       reservedSlot==reserved && issuedSequence==issued);
            };
            reject(seq,tag,4);
            reject(seq,0,4);
            reject(seq,tag);
            reject(seq,0);
            presenter.swap.delivered=true;
            NGPSwap idle{};
            assert(presenter.waitSwap(1,10,&idle)==kIOReturnTimeout);
            assert(writerActive() && presenter.swap.offered);
            // An in-progress mapper owns publication. A racing completion
            // cannot consume that offer or release the mapper's guard.
            slotBusy=1;
            assert(leaseSlot(1,seq,&grant)==kIOReturnBusy);
            reject(seq,tag);
            reject(seq,0);
            reject(seq,kIOReturnNoMemory);
            assert(slotBusy && writerActive());
            slotBusy=0;
            reject(seq+1,tag);
            reject(0,tag);
            reject(seq,tagged+(key%3));
            issuedSequence=seq+1;
            reject(seq,tag);
            reject(seq,0);
            issuedSequence=seq;
            reservedSlot=key%3+1;
            reject(seq,tag);
            reject(seq,0);
            reservedSlot=key;
            presenter.online=false;
            reject(seq,tag);
            reject(seq,0);
            presenter.online=true;
            presenter.swap.sequence=seq+1;
            reject(seq,tag);
            reject(seq,0);
            presenter.swap.sequence=seq;
            assert(writerActive());
            expectStatus=fallback==2 ? kIOReturnNoMemory : 0;
            expectSlot=fallback ? 0 : key;
            expectOff=fallback ? 1 : 0;
            expectReservation=key;
            assert(submit(seq,fallback ? unsigned(expectStatus) : tag)==kIOReturnSuccess);
            assert(seen==before+1 && !memory.refs && !locked && !completedSlot);
            assert(submit(seq,tag)==kIOReturnBadArgument && seen==before+1);
            views[key-1]=nullptr;
        }
    }
    assert(seen==9 && native_gop_gpu_completions==6 && native_gop_gpu_failures==3);
    // No slot requested, reserved but unused, and a failed first mapping.
    // All three use the ordinary staging reply without a DIRECT tag.
    for (unsigned mode=0; mode<3; ++mode) {
        directOff=0;
        expectReservation=mode ? 1 : 0;
        expectSlot=expectStatus=0;
        expectOff=mode==2;
        if (mode) assert(nx769j_gc_reserve(0));
        seqInFlight=issuedSequence=200+mode;
        memory.retain();
        presenter.swap={true,true,seqInFlight,&presenter,&memory,nullptr,4,1,1,1};
        if (mode==2) {
            duringMap=[] {
                assert(slotBusy && !askedSlot && !writerActive());
                assert(submit(seqInFlight,0)==kIOReturnBadArgument);
                assert(slotBusy && !directOff && issuedSequence==seqInFlight);
            };
            SlotMapping grant{};
            assert(leaseSlot(1,seqInFlight,&grant)==kIOReturnNotReady);
            assert(!slotBusy && !grant.address && directOff);
            duringMap=nullptr;
        }
        assert(submit(seqInFlight,tagged)==kIOReturnBadArgument);
        assert(submit(seqInFlight,0)==kIOReturnSuccess);
        assert(!memory.refs && !locked && !reservedSlot && seen==10+mode);
    }
    assert(native_gop_gpu_completions==9 && native_gop_gpu_failures==3);
    directOff=0;
    issuedSequence=301;
    askedSlot=reservedSlot=1;
    crossFrame=true;
    assert(!nx769j_gc_pa_active(slotBase));
    assert(!crossFrame && issuedSequence==302 && !reservedSlot);
    assert(submit(0,14)==kIOReturnSuccess && disabled);
}
"""


def presenter_parts(text):
    mainline = '#define NX769J_GOP_MAINLINE 1' in text
    state = text[text.index('    struct {bool offered'):text.index('    void abandonSwap(')]
    methods = text[text.index('IOReturn NativeGOPPresenter::waitSwap('):
                   text.index('extern "C" void native_gop_presenter_set_source(')]
    if mainline:
        state = 'struct NativeGOPClient {};\n    NativeGOPClient *gpuConnection=nullptr;\n' + state
        state += '    void abandonSwap(NativeGOPClient *client=nullptr);\n    bool withdraw(void *);\n'
        methods = ('''static bool taskLive=true;
bool task_is_active(task_t t) { assert(t); return taskLive; }
void native_legacy_gpu_delivered(void *p) { assert(p && locked); }
''' + text[text.index('bool NativeGOPPresenter::withdraw('):
           text.index('extern "C" bool native_gop_gpu_withdraw(')] + methods)
    else:
        state += '    void abandonSwap();\n'
    return state, methods, mainline


class PresenterMapping(unittest.TestCase):
    def test_rejected_completions_leave_lease_untouched(self):
        build = runpy.run_path(str(BUILDER))
        upstream = build['TREE'] / 'drivers/GopFramebuffer/NativeGOPPresenter.cpp'
        if not upstream.exists():
            self.skipTest('Set NX769J_DISPLAY_TREE to the pinned UniXNU checkout')
        inc = (BUILDER.parents[1]/'package/display/Nx769jGpuPresenter.inc').read_text()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build['stage_presenter'](upstream, root)
            text = (root / upstream.name).read_text()
            state, methods, mainline = presenter_parts(text)
            handoff = text[text.index('IOReturn NativeGOPPresenter::handoffCall('):
                           text.index('// The scanout as a writable, retained descriptor')]
            # Separate the two existing statements in the unrelated wait
            # selector to satisfy GCC's misleading-indentation diagnostic.
            handoff = handoff.replace('sizeof(swap));return status;', 'sizeof(swap));\n        return status;')
            wire = inc[inc.index('    NGPComplete q={};'):inc.index('    if(op==NGP_METHOD_WAIT_SWAP && !result')]
            helper = ''
            if '#define NX769J_GOP_ACCEPT_HOOK 1' in text:
                first = inc.index('static bool nx769j_accept_handoff(')
                helper = '#define NX769J_GOP_ACCEPT_HOOK 1\n' + inc[first:inc.index('\n}', first)+2]
            fixture = MOCK[:MOCK.index('void native_legacy_gpu_complete(')] + (
                'void native_legacy_gpu_complete(void *, int);\n' +
                MOCK[MOCK.index('struct Ref {'):MOCK.index('struct NGPSwap')])
            fixture = fixture.replace('unsigned va=0;', 'uint64_t getPhysicalAddress(){ return 0; } unsigned va=0;')
            fixture += '#include <cstring>\n#include "NativeGOPWire.h"\n'
            fixture += MOCK[MOCK.index('struct NativeGOPPresenter {'):] + state
            fixture += ('NGPMode mode{};\n'
                        'static IOReturn handoffCall(uint32_t,task_t,const void *,size_t,void *,size_t); };\n')
            lease = inc[inc.index('struct SlotMapping '):inc.index('void beginCounters(')]
            active = inc[inc.index('extern "C" bool nx769j_gc_pa_active(uint64_t pa) {'):
                         inc.index('extern "C" void nx769j_check_pixels(')]
            lease += inc[inc.index('extern "C" bool nx769j_gc_reserve(unsigned slot) {'):
                         inc.index('extern "C" void nx769j_gc_disable(')]
            case = COMPLETION.replace('@LEASE@', lease).replace('@ACTIVE@', active).replace('@HELPER@', helper)
            case = case.replace('@HANDOFF@', handoff).replace('@WIRE@', wire)
            if mainline:
                case = case.replace('nullptr,4,1,1,1};','nullptr,4,1,1,1,0};')
                case = case.replace('presenter.swap.delivered=true;', '''presenter.swap.delivered=true;
            reject(seq,tag); // Mapping has started, but is not published yet.
            IOMemoryMap srcMap{};
            srcMap.retain();
            presenter.swap.map=&srcMap;
            presenter.swap.task=1;
            NativeGOPPresenter::NativeGOPClient other;
            presenter.gpuConnection=&other;
            reject(seq,tag);
            presenter.gpuConnection=nullptr;
            assert(presenter.completeSwap(seq,0,&other)==kIOReturnBadArgument);''')
                case = case.replace('        if (mode==2) {','''        IOMemoryMap srcMap{};
        srcMap.retain();
        presenter.swap.map=&srcMap;
        presenter.swap.task=1;
        if (mode==2) {''')
                case = case.replace('assert(!memory.refs && !locked', 'assert(!srcMap.refs && !memory.refs && !locked')
            (root/'completion.cpp').write_text(fixture + methods + case)
            compiler = os.getenv('CXX') or shutil.which('clang++') or shutil.which('g++')
            binary = root/'completion.exe'
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', upstream.parent,
                            *shlex.split(os.getenv('CXXFLAGS', '')), '-UNDEBUG', 'completion.cpp', '-o', binary],
                           cwd=root, check=True)
            subprocess.run([binary], cwd=root, check=True, timeout=10)

    def test_mapping_and_teardown(self):
        build = runpy.run_path(str(BUILDER))
        upstream = build['TREE'] / 'drivers/GopFramebuffer/NativeGOPPresenter.cpp'
        if not upstream.exists():
            self.skipTest('Set NX769J_DISPLAY_TREE to the pinned UniXNU checkout')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build['stage_presenter'](upstream, root)
            text = (root / upstream.name).read_text()
            state, methods, mainline = presenter_parts(text)
            source = root / 'mapping.cpp'
            cases = CASES
            if mainline:
                cases = cases.replace('nullptr,4,1,1,1};','nullptr,4,1,1,1,0};')
                cases = cases.replace('==kIOReturnAborted);', '==kIOReturnTimeout);')
                cases = cases.replace('p.completeSwap(3,1)', 'p.completeSwap(3,1,nullptr)')
                cases = cases.replace('p.completeSwap(4,0)', 'p.completeSwap(4,0,nullptr)')
                cases = cases.replace('    p.abandonSwap();\n', '''    offer(5);
    NativeGOPPresenter::NativeGOPClient owner,other;
    assert(!p.waitSwap(1,10,&out,&owner));
    assert(!p.withdraw(&p)); // The mapped writer is live.
    p.abandonSwap(&other);
    assert(p.swap.offered && p.gpuConnection==&owner);
    assert(p.completeSwap(5,0,&other)==kIOReturnBadArgument);
    assert(p.completeSwap(5,0,nullptr)==kIOReturnBadArgument);
    taskLive=false;
    assert(p.withdraw(&p));
    assert(!p.swap.offered && !p.gpuConnection && !p.gpuClient && !taskRefs);
    taskLive=true;
    p.abandonSwap();
''')
            source.write_text(MOCK + state + '};\n' + methods + cases)
            binary = root / 'mapping.exe'
            compiler = os.getenv('CXX') or shutil.which('clang++') or shutil.which('g++')
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            *shlex.split(os.getenv('CXXFLAGS', '')), '-UNDEBUG',
                            str(source), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
