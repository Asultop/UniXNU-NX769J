"""Exercise the Resident frame-cost selector alongside the existing GOP payloads."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
DISPLAY = ROOT/'package/display'
SOURCE = (DISPLAY/'Nx769jGpuPresenter.inc').read_text(encoding='utf-8')
CXX = os.getenv('CXX') or shutil.which('clang++') or shutil.which('g++')


def harness():
    state = SOURCE[SOURCE.index('static nx769j_cost::Gate frameCosts;'):
                   SOURCE.index('extern "C" void nx769j_cp_record')]
    branch = SOURCE[SOURCE.index('extern "C" IOReturn native_gop_handoff_call('):
                    SOURCE.index('        NGPMode mode={};')]
    dispatch = SOURCE[SOURCE.index('    if(op==NGP_METHOD_WAIT_SWAP && !result'):
                      SOURCE.index('    if(op==NGP_METHOD_MODE)IOLog')]
    return STUB + state + branch + r"""
        return kIOReturnSuccess;
    }
    return kIOReturnUnsupported;
}
static void completion(uint32_t op,int result,uint64_t sequence) {
    NGPSwap data={sequence};
    void *out=&data;
    size_t outSize=sizeof(data);
    NGPSwap q={sequence};
""" + dispatch + '}\n' + CASES


STUB = r"""
#include <cassert>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <thread>
#include <vector>
#include "Nx769jPixelProof.h"
#include "Nx769jFrameCost.h"
using IOReturn=int;
using task_t=int*;
enum { kIOReturnSuccess, kIOReturnNotReady, kIOReturnBadArgument, kIOReturnBusy,
       kIOReturnUnsupported, NGP_METHOD_PRESENT, NGP_METHOD_WAIT_SWAP, NGP_METHOD_COMPLETE_SWAP };
static int a,b;
static task_t caller=&a, compositor=&a;
static unsigned pipes=3,failed,ready,reservedSlot,askedSlot;
static uint64_t issuedSequence,gcTimedSequence,pendingDigest[3],time_ns;
static char lastLine[512];
static unsigned logs;
struct NGPSwap {uint64_t sequence;};
struct GpuStamp {uint64_t sequence; uint32_t gpuUs,valid;};
struct SlotMapping {uint64_t a,b,c;};
struct Mapping {uint64_t a,b;};
static task_t current_task(){return caller;}
static unsigned nx769j_dpu_pipe_mask(){return pipes;}
static int leaseSlot(task_t,uint64_t,void*){return 80;}
static int endCounters(GpuStamp s){gcTimedSequence=s.sequence;return 90;}
static void beginCounters(uint64_t n){assert(issuedSequence==n);}
static uint64_t mach_absolute_time(){return time_ns;}
static void absolutetime_to_nanoseconds(uint64_t t,uint64_t *n){*n=t;}
#define IOLog(...) do { ++logs; snprintf(lastLine,sizeof(lastLine),__VA_ARGS__); } while(0)
#if NX769J_RESIDENT_IO
"""


CASES = r"""
int main(){
    using namespace nx769j_cost;
    static_assert(sizeof(Report)==48 && sizeof(nx769j_pixel::Proof)==40);
    Report r={4,0x4e584331,{1,2,3,4,5,6,7,8,UINT32_MAX}};
    auto send=[](const void *input,size_t size,void *out=nullptr,size_t cap=0) {
        return native_gop_handoff_call(NGP_METHOD_PRESENT,caller,input,size,out,cap);
    };
    auto cost=[&]{return send(&r,sizeof(r));};
    completion(NGP_METHOD_WAIT_SWAP,0,4);
    GpuStamp stamp={4,126,1};
    assert(send(&stamp,sizeof(stamp))==90 && gcTimedSequence==4);
    SlotMapping slot{};
    assert(send(&r.sequence,8,&slot,sizeof(slot))==80);
    nx769j_pixel::Proof proof={4,0,2790,0,UINT32_MAX,UINT32_MAX,0,9,9};
    reservedSlot=askedSlot=1;
    assert(send(&proof,sizeof(proof))==kIOReturnSuccess);
    const uint64_t digest=pendingDigest[0];
    assert(digest==((4ULL<<32)|9));
    struct Pass {uint64_t seq;uint32_t data[6];} passes={4,{}};
    assert(send(&passes,sizeof(passes))==kIOReturnSuccess);
    assert(send(&proof,sizeof(proof))==kIOReturnBusy && logs==2);
#if NX769J_RESIDENT_IO
    assert(!nx769j_frame_cost_sequence() && cost()==kIOReturnNotReady);
    ready=1;
    caller=&b;assert(cost()==kIOReturnNotReady);caller=&a;
    assert(native_gop_handoff_call(NGP_METHOD_PRESENT,&b,&r,48,nullptr,0)==kIOReturnNotReady);
    assert(native_gop_handoff_call(NGP_METHOD_PRESENT,nullptr,&r,48,nullptr,0)==kIOReturnNotReady);
    assert(native_gop_handoff_call(0x7001,&a,&r,48,nullptr,0)==kIOReturnUnsupported);
    pipes=1;assert(cost()==kIOReturnNotReady);pipes=3;
    failed=1;assert(cost()==kIOReturnNotReady);failed=0;
    assert(send(nullptr,48)==kIOReturnBadArgument && send(&r,47)==kIOReturnBadArgument);
    assert(send(&r,49)==kIOReturnBadArgument && send(&r,48,&r,1)==kIOReturnBadArgument);
    r.magic^=1;assert(cost()==kIOReturnBadArgument);r.magic^=1;
    r.sequence=0;assert(cost()==kIOReturnBadArgument);r.sequence=4;
    issuedSequence=3;assert(cost()==kIOReturnBadArgument);issuedSequence=4;
    gcTimedSequence=5;assert(cost()==kIOReturnBadArgument);gcTimedSequence=4;
    assert(logs==2 && nx769j_frame_cost_sequence()==0);
    time_ns=123456789;
    unsigned char unaligned[49];
    memcpy(unaligned+1,&r,48);
    // MIG can supply a non-null buffer when requested output size is zero.
    assert(send(unaligned+1,48,&r,0)==kIOReturnSuccess);
    assert(!strcmp(lastLine,"NX769J COST seq=4 us=123456 q=1 cold=2 compile=3 lock=4 drain=5 "
                   "scheduled=6 shadow=7 writer=8 timeout=4294967295\n"));
    assert(nx769j_frame_cost_sequence()==4 && cost()==kIOReturnBusy && logs==3);
    assert(pendingDigest[0]==digest && issuedSequence==4 && gcTimedSequence==4 &&
           !failed && askedSlot==1 && reservedSlot==1);
    reservedSlot=askedSlot=0;
    r.sequence=5;gcTimedSequence=5;
    completion(NGP_METHOD_WAIT_SWAP,0,5);
    completion(NGP_METHOD_COMPLETE_SWAP,0,5);
    assert(cost()==kIOReturnBusy && nx769j_frame_cost_sequence()==4);
    r.sequence=0x100000001ULL;gcTimedSequence=r.sequence;
    completion(NGP_METHOD_WAIT_SWAP,0,r.sequence);
    completion(NGP_METHOD_COMPLETE_SWAP,0,5);
    completion(NGP_METHOD_COMPLETE_SWAP,kIOReturnBadArgument,r.sequence);
    assert(cost()==kIOReturnSuccess && nx769j_frame_cost_sequence()==r.sequence);

    Gate gate{};
    for(uint64_t i=1;i<=120;i++){
        r.sequence=i;gate.issue(i);
        assert(gate.accept(r,i,i,900001+i)==Result::Accepted);
    }
    r.sequence=121;gate.issue(121);
    assert(gate.accept(r,121,121,900000)==Result::Busy);
    assert(gate.accept(r,121,121,1000001)==Result::Busy);
    assert(gate.accept(r,121,121,1900001)==Result::Busy);
    assert(gate.latest()==120 && gate.accept(r,121,121,1900002)==Result::Accepted);
    r.sequence=122;gate.issue(122);
    assert(gate.accept(r,122,122,1900002)==Result::Busy);
    assert(gate.accept(r,122,122,1900003)==Result::Accepted);

    Gate competing{};
    competing.issue(122);
    std::atomic<unsigned> winners{0};
    std::vector<std::thread> readers;
    for(unsigned i=0;i<12;i++) readers.emplace_back([&]{
        if(competing.accept(r,122,122,1)==Result::Accepted) ++winners;
        auto s=competing.latest();assert(!s || s==122);
    });
    for(auto &thread:readers)thread.join();
    assert(winners==1 && competing.latest()==122);
#else
    assert(cost()==kIOReturnBadArgument && pendingDigest[0]==digest && logs==2);
#endif
}
"""


class FrameCostKernel(unittest.TestCase):
    @unittest.skipUnless(CXX, 'C++17 compiler required')
    def test_selector_and_admission(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/'cost.cpp'
            exe = Path(tmp)/'cost.exe'
            source.write_text(harness(), encoding='ascii')
            for resident in (1, 0):
                with self.subTest(resident=resident):
                    subprocess.run([CXX, '-std=c++17', '-pthread', '-O2', '-Wall', '-Wextra', '-Werror',
                                    '-Wno-unused-function', '-Wno-unused-variable',
                                    f'-DNX769J_RESIDENT_IO={resident}', '-I', DISPLAY,
                                    source, '-o', exe], check=True)
                    subprocess.run([exe], timeout=10, check=True)

    def test_wire_contract(self):
        patch = (ROOT/'patches/nativemetal/ios27/main-24d15979/0009-nx769j-frame-cost.patch').read_text()
        self.assertIn('0x4e584331u', patch)
        self.assertIn('Count == 9 && sizeof(Report) == 48', patch)
        self.assertIn('uint64_t body[6]', patch)
        self.assertLess(SOURCE.index('task!=current_task()'), SOURCE.index('frameCosts.accept('))
        self.assertIn('if(op==NGP_METHOD_COMPLETE_SWAP && !result)frameCosts.close(q.sequence);', SOURCE)


if __name__ == '__main__':
    unittest.main()
