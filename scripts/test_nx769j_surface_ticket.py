"""Exercise the exact driver methods from the board patch without touching a GPU."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches/drivers/Adreno740/nx769j-zzz-ios27-display-fence.patch'


def method(name):
    code = '\n'.join(line[1:] for line in PATCH.read_text(encoding='utf-8').splitlines()
                     if line.startswith((' ', '+')))
    start = code.index('bool ' + name + '(')
    # An exported function may have a forward declaration.
    if code[start:code.index('\n', start)].endswith(';'):
        start = code.index('bool ' + name + '(', start + 1)
    return code[start:code.index('\n}', start) + 2]


TEST = r"""
#include "Nx769jDisplayFence.h"
#include "Nx769jGpuAccess.h"
#include <cassert>
#include <cstring>
using namespace nx769j_access;
using namespace nx769j_fence;
constexpr unsigned ArmSmmu4KWrite=2, kIOReturnSuccess=0, kIOMemoryMapperNone=1;
constexpr uint64_t P=4096;
struct Span {uint64_t offset,physical,bytes;};
struct Buffer {
    Span backing[3]{{0,20*P,P},{P,7*P,2*P},{3*P,30*P,P}};
    bool imported() const {return true;}
    const Span *spans() const {return backing;}
    size_t spanCount() const {return 3;}
    uint64_t bytes() const {return 4*P;}
};
struct NativeAdrenoVm {
    bool attached_=true,poisoned_=false;
    struct Mapping {Buffer *memory;unsigned jobs,spans,mapped_spans,permissions;};
    Buffer buf;
    Mapping m{&buf,1,3,3,ArmSmmu4KWrite};
    const Mapping *find(uint64_t h)const{return h==7?&m:nullptr;}
    bool surfaceWrites(const Plan &,const Surface &,unsigned &,bool &) const;
};
struct NativeAdrenoSubmit {
    bool attached_=true,poisoned_=false;
    Idle display_idle_{};
    struct Job {bool active,nx_suppressed;uint32_t fence,replays; NativeAdrenoVm *vm; Plan plan;};
    Job jobs_[4]{};
    bool surfaceTicket(const Surface &,uint32_t,uint32_t &);
};
using IOByteCount=uint64_t;
static bool held,busy;
static bool IOLockTryLock(int) {assert(!held);return held=!busy;}
static void IOLockUnlock(int) {assert(held);held=false;}
struct IOMemoryDescriptor {
    unsigned prepared=0,completed=0;
    bool fail=false;
    uint64_t phys=7*P;
    uint64_t getLength()const{return 2*P;}
    int prepare(){assert(!held); ++prepared;return 0;}
    uint64_t getPhysicalSegment(uint64_t off,uint64_t *size,unsigned flag) {
        assert(!held && flag==kIOMemoryMapperNone);*size=P;
        return off==0?13*P:phys;
    }
    int complete(){assert(!held);++completed;return fail;}
};
static NativeAdrenoSubmit submit;
static struct {bool published; NativeAdrenoSubmit *submit; int lock;} g{true,&submit,1};
@METHODS@
int main() {
    NativeAdrenoVm vm;
    IOMemoryDescriptor memory;
    uint64_t pages[Surface::Slots]{};
    auto test = [&](uint32_t target, bool ok, uint32_t wanted=0) {
        uint32_t actual=0x1337;
        assert(nx769j_surface_ticket(&memory,pages,target,&actual)==ok);
        assert(actual==(ok?wanted:0x1337u));
        assert(!held && memory.prepared==memory.completed);
    };
    test(100,true);
    auto &a=submit.jobs_[0], &b=submit.jobs_[1], &c=submit.jobs_[2];
    a.active=true;a.vm=&vm;a.fence=94;
    test(100,false);
    a.plan.complete=true;a.plan.count=1;a.plan.entries[0]={7,0,Write|4};
    test(100,true,94);
    b=a;b.fence=99;
    c=a;c.fence=97;
    test(100,true,99);
    test(98,true,97);
    test(93,true,0);
    b.plan.entries[0]={7,1,Read|1};
    c.plan.entries[0]={7,2,Write|2};
    test(100,true,94);
    a.fence=0xfffffffe;
    test(2,true,0xfffffffe);
    a.fence=94;
    b.replays=1;
    test(100,false);
    b.replays=0;b.nx_suppressed=true;
    test(100,false);
    b.nx_suppressed=false;
    b.plan.entries[0].handle=9;
    test(100,false);
    b.plan.entries[0].handle=7;
    vm.m.mapped_spans=2;
    test(100,false);
    vm.m.mapped_spans=3;vm.m.jobs=0;
    test(100,false);
    vm.m.jobs=1;
    vm.buf.backing[2].physical=0; // Invalid page after a known overlap.
    test(100,false);
    vm.buf.backing[2].physical=30*P;
    vm.buf.backing[2].offset=2*P;
    test(100,false);
    vm.buf.backing[2].offset=3*P;
    busy=true;test(100,false);busy=false;
    memory.fail=true;test(100,false);memory.fail=false;
    memory.phys=17;test(100,false);memory.phys=7*P;
    a.fence=0;test(100,false);
    a.fence=100+0x80000000u;test(100,false);
    a.fence=94;test(0,false);
    submit.display_idle_.submitting=true;
    test(100,false);
    submit.display_idle_.submitting=false;
    test(100,true,94);
    unsigned budget=3;
    bool overlap=false;
    Surface surface{pages};
    assert(!vm.surfaceWrites(a.plan,surface,budget,overlap));
    budget=4;
    assert(vm.surfaceWrites(a.plan,surface,budget,overlap) && overlap && !budget);
    for(auto &page:pages)page=P;
    budget=4;overlap=false;
    assert(!vm.surfaceWrites(a.plan,surface,budget,overlap));
    assert(!overlap);
}
"""


class SurfaceTicket(unittest.TestCase):
    def test_latest_frozen_writer_and_fallback(self):
        cxx = shutil.which('clang++') or shutil.which('g++') or shutil.which('c++')
        self.assertIsNotNone(cxx)
        methods = '\n'.join(method(name) for name in (
            'NativeAdrenoVm::surfaceWrites', 'NativeAdrenoSubmit::surfaceTicket',
            'nx769j_surface_ticket'))
        with tempfile.TemporaryDirectory() as temp:
            src, exe = Path(temp) / 'ticket.cpp', Path(temp) / 'ticket.exe'
            src.write_text(TEST.replace('@METHODS@', methods), encoding='utf-8')
            subprocess.run([cxx, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-I', str(ROOT / 'package/gpu'), str(src), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
