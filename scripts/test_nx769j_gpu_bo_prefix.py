"""Check the production BO scope, VM predicate and presenter using host primitives."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
OBJECTS = runpy.run_path(str(ROOT / 'scripts/build-nx769j-resident-objects.py'))

C = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#define TRUE true
#define UPL_SET_IO_WIRE 0x1000u
#define UPL_SET_LITE 0x400u
#define VM_PURGABLE_DENY 3
#define MEMORY_OBJECT_COPY_NONE 1
#define VM_WIMG_MASK 0xffu
#define HAS_DEFAULT_CACHEABILITY(value) ((value)==0)
#define is_kernel_object(o) ((o)->kernel)
#define vm_object_lock_assert_exclusive(o) assert((o)->exclusive)
extern bool nx769j_bo_claim_prefix(const void *,const void *,const void *);
struct Object {
    bool alive, terminating, internal, private, phys_contiguous, blocked_access, code_signed;
    bool kernel, exclusive, true_share, vo_copy, pager, pager_created, shadow;
    uint64_t vo_size, paging_offset;
    unsigned purgable, copy_strategy, resident_page_count, wired_page_count, wimg_bits;
};
bool select_prefix(unsigned fault, void *upl_ptr, void *user_page_list, unsigned *page_list_count) {
    struct Object obj={.alive=true,.internal=true,.exclusive=true,.true_share=true,
        .vo_size=82ULL<<20,.purgable=VM_PURGABLE_DENY,.copy_strategy=MEMORY_OBJECT_COPY_NONE};
    struct Object *object=&obj,*compressor_object=NULL;
    bool need_pl_req_end=true,fast_path_empty_req=false,fast_path_full_req=false;
    bool set_cache_attr_needed=false;
    unsigned PAGE_SIZE=4096,MAX_UPL_SIZE_BYTES=64u<<20;
    unsigned size=MAX_UPL_SIZE_BYTES,original_size=size;
    unsigned vm_page_free_count=20992+1000,vm_page_free_target=1000;
    unsigned cntrl_flags=UPL_SET_IO_WIRE|UPL_SET_LITE;
    uint64_t offset=0,original_offset=0;
    switch(fault){
    case 0:break;
    @FAULTS@
    default:assert(0);
    }
#include "Nx769jBoPrefix.inc"
    assert(fast_path_full_req==(fault==34));
    assert(fast_path_empty_req==(set_cache_attr_needed || fault==35));
    return set_cache_attr_needed;
}
'''

FAULTS = [
    'PAGE_SIZE=16384', '--MAX_UPL_SIZE_BYTES', 'size=18u<<20;offset=original_offset=64u<<20',
    '--original_size', 'original_offset=1', 'offset=1', 'cntrl_flags=0', 'user_page_list=NULL',
    'page_list_count=NULL', '--vm_page_free_count', 'vm_page_free_target=UINT32_MAX',
    'need_pl_req_end=false', 'compressor_object=&obj', 'obj.kernel=true', 'obj.alive=false',
    'obj.terminating=true', 'obj.internal=false', 'obj.private=true', 'obj.phys_contiguous=true',
    'obj.blocked_access=true', 'obj.code_signed=true', '--obj.vo_size', 'obj.purgable=0',
    'obj.copy_strategy=0', 'obj.true_share=false', 'obj.resident_page_count=1', 'obj.wired_page_count=1',
    'obj.vo_copy=true', 'obj.pager=true', 'obj.pager_created=true', 'obj.shadow=true',
    'obj.paging_offset=4096', 'obj.wimg_bits=1', 'fast_path_full_req=true', 'fast_path_empty_req=true',
    'obj.vo_size=size', *(f'cntrl_flags^=1u<<{n}' for n in range(32)),
]

CPP = r'''
#include <cassert>
#include <cstdint>
#include <initializer_list>
#include <thread>
using thread_t=void *;
using IOReturn=int;
constexpr IOReturn kIOReturnBadArgument=4;
static thread_t current_thread() { static thread_local int token;return &token; }
static void *compositor,*task;
static int32_t presenterPid,caller;
static void *current_task() {return task;}
static int proc_selfpid() {return caller;}
@PRESENTER@
struct IOGeneralMemoryDescriptor {};
struct IOBufferMemoryDescriptor:IOGeneralMemoryDescriptor {
    uint64_t capacity=82ULL<<20,length=capacity;
    unsigned calls=0,scenario=0;
    int result=0;
    uint64_t getLength() const {return length;}
    uint64_t getCapacity() const {return capacity;}
    IOReturn prepare();
};
#include "Nx769jBoWire.inc"
extern "C" bool select_prefix(unsigned,void *,void *,unsigned *);
IOReturn IOBufferMemoryDescriptor::prepare() {
    ++calls;
    int slot=0,list=0,other=0;
    unsigned count=16384,another=16384;
    IOBufferMemoryDescriptor rival;
    assert(!nxBoWire.arm(&rival,&slot,&list,&count));
    if(scenario==1) {
        assert(!nxBoWire.arm(this,&slot,&list,&count));
        return result;
    }
    assert(!nxBoWire.arm(this,nullptr,&list,&count));
    assert(!nxBoWire.arm(this,&slot,nullptr,&count));
    assert(!nxBoWire.arm(this,&slot,&list,nullptr));
    if(scenario==2)return result;
    assert(nxBoWire.arm(this,&slot,&list,&count));
    assert(!nxBoWire.arm(this,&other,&list,&count));
    assert(!select_prefix(0,&other,&list,&count));
    assert(!select_prefix(0,&slot,&other,&count));
    assert(!select_prefix(0,&slot,&list,&another));
    --count;
    assert(!select_prefix(0,&slot,&list,&count));
    ++count;
    for(unsigned i=1;i<=@COUNT@;i++)assert(!select_prefix(i,&slot,&list,&count));
    if(scenario==3) {
        nxBoWire.disarm();
        assert(!select_prefix(0,&slot,&list,&count));
        return result;
    }
    if(scenario==4) {
        rival.scenario=1;
        uint8_t nested=88;
        assert(!nx769j_bo_prepare_prefix_path(&rival,&nested) && !nested);
        std::thread conflict([&] {
            uint8_t code=77;
            assert(!select_prefix(0,&slot,&list,&count));
            assert(!nx769j_bo_prepare_prefix_path(&rival,&code) && !code);
        });
        conflict.join();
        assert(rival.calls==2);
    }
    assert(select_prefix(0,&slot,&list,&count));
    assert(!select_prefix(0,&slot,&list,&count));
    nxBoWire.disarm();
    return result;
}
int main() {
    int oldTask,newTask;
    assert(!nx769j_is_current_presenter());
    presenterPid=caller=42;
    assert(!nx769j_is_current_presenter());
    compositor=&oldTask; task=&newTask;
    assert(!nx769j_is_current_presenter());
    task=&oldTask;
    assert(nx769j_is_current_presenter());
    caller=43;
    assert(!nx769j_is_current_presenter());
    uint8_t code=0;
    IOBufferMemoryDescriptor sample;
    assert(nx769j_bo_prepare_prefix_path(nullptr,&code)==kIOReturnBadArgument);
    assert(nx769j_bo_prepare_prefix_path(&sample,nullptr)==kIOReturnBadArgument && !sample.calls);
    for(unsigned mode=0;mode<6;++mode)for(int result:{0,5}) {
        IOBufferMemoryDescriptor d;
        d.scenario=mode;
        if(mode==1)d.capacity-=4096;
        if(mode==5){d.scenario=1;d.length-=4096;}
        d.result=result;
        code=77;
        assert(nx769j_bo_prepare_prefix_path(&d,&code)==result && d.calls==1);
        assert(code==((mode==1 || mode==2 || mode==5)?0:mode==3?1:2));
        assert(!nxBoWire.owner && !nxBoWire.descriptor && !nxBoWire.upl && !nxBoWire.count &&
               !nxBoWire.pages && !nxBoWire.invoked && !nxBoWire.selected);
    }
}
'''


class Prefix(unittest.TestCase):
    def test_profile(self):
        enabled = OBJECTS['bo_prefix_enabled']
        cfg = dict(NX769J_GPU_BO_PREFIX='1', XNU_RESIDENT_DRIVERS='1', XNU_RESIDENT_IO='1',
                   NX769J_GPU_CACHE_RANGES='1', NX769J_RESIDENT_DIRECT='1', NX769J_ORDERLY_EDL='1',
                   UNIXNU_IPSW_BUILD='24A446', NX769J_METAL_PROFILE='r272')
        self.assertFalse(enabled({}))
        self.assertTrue(enabled(cfg))
        for key in (*cfg, 'NX769J_GPU_PREPARED_RUNS'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                enabled(dict(cfg, **{key: 'invalid'}))
        self.assertEqual(OBJECTS['indices'](['vm_pageout.o','IOMemoryDescriptor.cpo'],
                                           OBJECTS['BO_PREFIX']), {'vm_pageout': 0, 'IOMemoryDescriptor': 1})

    @unittest.skipUnless(shutil.which('gcc') and shutil.which('g++'), 'C11 and C++17 compilers required')
    def test_wire_scope(self):
        presenter = (ROOT/'package/display/Nx769jGpuPresenter.inc').read_text()
        source = presenter[presenter.index('extern "C" int32_t nx769j_presenter_pid(void) {'):
                           presenter.index('extern "C" void nx769j_display_client_opened(void) {')]
        flags = ['-O2', '-Wall', '-Wextra', '-Werror', '-UNDEBUG', '-DNX769J_RESIDENT_IO=1',
                 '-DNX769J_GPU_BO_PREFIX=1', '-I', str(ROOT/'package/gpu')]
        if os.environ.get('NX769J_DRIVER_SANITIZERS') == '1':
            flags += ['-fsanitize=address,undefined','-fno-sanitize-recover=all']
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            scenarios = '\n'.join(f'case {i}: {line};break;' for i,line in enumerate(FAULTS,1))
            (work/'gate.c').write_text(C.replace('@FAULTS@', scenarios))
            (work/'scope.cpp').write_text(CPP.replace('@PRESENTER@',source).replace('@COUNT@',str(len(FAULTS))))
            subprocess.run(['gcc', *flags, '-std=c11', '-c', 'gate.c'], cwd=work, check=True)
            subprocess.run(['g++', *flags, '-std=c++17', '-pthread', 'scope.cpp', 'gate.o', '-o', 'prefix.exe'],
                           cwd=work, check=True)
            subprocess.run([work/'prefix.exe'], check=True, timeout=15)


if __name__ == '__main__':
    unittest.main()
