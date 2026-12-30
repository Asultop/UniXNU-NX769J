"""Check the Resident presenter snapshot without a GPU, user process or device."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
DISPLAY = ROOT/'package/display'
SOURCE = (DISPLAY/'Nx769jGpuPresenter.inc').read_text(encoding='utf-8')
CALLBACKS = SOURCE[SOURCE.index('extern "C" void nx769j_cp_record'):
                   SOURCE.index('extern "C" int32_t nx769j_presenter_pid')]
CC = os.getenv('CXX') or shutil.which('g++') or shutil.which('clang++')


STUBS = r"""
#include <atomic>
#include <cassert>
#include <cstdint>
#include <thread>
#include "Nx769jCpTiming.h"
#if NX769J_RESIDENT_IO
#include "Nx769jProducerStamp.h"
#ifdef NX769J_GOP_CLIENT_CLOSE
#include "../gpu/Nx769jGopClient.h"
static nx769j_handoff::Owner nxGopOwner;
#endif
static uint64_t now;
static uint64_t mach_absolute_time(){return now;}
extern "C" void nx769j_producer_record(uint32_t,uint32_t,uint32_t,uint64_t,uint64_t);
extern "C" bool nx769j_producer_snapshot(uint64_t *,uint64_t *,uint64_t *);
#endif
static uint64_t gcSequence = 123;
static nx769j_cp::Slots gcCp;
"""


CASES = r"""
int main(){
    nx769j_cp_record(61,7,7,31,100,19300);
    assert(gcCp.get(123,61,7)==1000);
#if NX769J_RESIDENT_IO
    uint64_t at=8,jobs=9,ticks=10;
    auto read=[&]{return nx769j_producer_snapshot(&at,&jobs,&ticks);};
    assert(!read() && at==8 && jobs==9 && ticks==10);
    nx769j_producer_record(1,1,31,100,101); // unusable observation clock
    now=100;
    nx769j_producer_record(0,0,31,100,101);
    assert(!read());
    nx769j_producer_record(1,64,31,100,19300);
    assert(read() && at==100 && jobs==1 && ticks==19200);
    assert(!nx769j_producer_snapshot(nullptr,&jobs,&ticks));
    assert(!nx769j_producer_snapshot(&at,nullptr,&ticks));
    assert(!nx769j_producer_snapshot(&at,&jobs,nullptr));
    assert(!nx769j_producer_snapshot(&jobs,&jobs,&ticks));
    nx769j_cp_record(61,8,8,31,100,19300);
    assert(read() && at==100 && jobs==1 && ticks==19200);
    now=321;
    nx769j_producer_record(2,66,31,10,22); // overwritten CP slot
    nx769j_producer_record(3,3,30,10,22);
    nx769j_producer_record(4,4,31,0,22);
    nx769j_producer_record(5,5,31,22,22);
    nx769j_producer_record(6,6,31,23,22);
    nx769j_producer_record(7,7,31,100,192000101);
    assert(read() && at==321 && jobs==7 && ticks==19200);
    now=500;
    nx769j_producer_record(UINT32_MAX,1,31,100,192000100);
    nx769j_producer_record(1,1,31,201,202); // preserve a sub-microsecond tick
    assert(read() && at==500 && jobs==9 && ticks==192019201);
    assert(gcCp.get(123,61,7)==1000 && gcCp.get(123,61,8)==1000);
    nx769j_producer::Stamp partial{};
    partial.sequence=3;
    assert(!partial.snapshot(&at,&jobs,&ticks) && at==500 && jobs==9 && ticks==192019201);
    partial.sequence=UINT64_MAX-1;
    partial.record(100,1,1,31,1,2);
    assert(partial.sequence==UINT64_MAX-1);
    partial.sequence=2;
    partial.ticks=UINT64_MAX;
    partial.record(100,1,1,31,1,2);
    assert(partial.sequence==2 && partial.ticks==UINT64_MAX);

    // One GPU writer and several concurrent display/status readers.
    nx769j_producer::Stamp sample{};
    std::atomic<unsigned> readers{0};
    std::atomic<bool> done{false};
    auto reader=[&]{
        uint64_t previous=0;
        readers.fetch_add(1);
        do {
            uint64_t t=0,n=0,cp=0;
            if(sample.snapshot(&t,&n,&cp)){
                assert(t==n*13 && n>=previous && n && cp==n*97);
                previous=n;
            }else assert(!t && !n && !cp);
        }while(!done.load());
    };
    std::thread a(reader),b(reader),c(reader);
    while(readers.load()!=3)std::this_thread::yield();
    for(uint32_t i=1;i<=100000;i++)sample.record(uint64_t(i)*13,i,i,31,10,107);
    done.store(true);
    a.join();b.join();c.join();
    assert(sample.snapshot(&at,&jobs,&ticks) && at==1300000 && jobs==100000 && ticks==9700000);
    assert(!nx769j_producer_closed());
#ifdef NX769J_GOP_CLIENT_CLOSE
    int channel,other;
    assert(nxGopOwner.admit(&channel,true));
    assert(!nxGopOwner.close(&other) && read() && at==500);
    nx769j_handoff::Calls calls;
    assert(calls.enter() && !calls.close() && !calls.enter());
    assert(!nx769j_producer_closed() && read());
    // Retirements can race the last handoff call on another thread.
    std::atomic<bool> started{false}, stop{false};
    std::thread retiring([&] {
        do {
            nx769j_producer_record(9,9,31,1,101);
            started.store(true);
        } while(!stop.load());
    });
    while(!started.load()) std::this_thread::yield();
    assert(calls.leave() && nxGopOwner.close(&channel) && nx769j_producer_closed());
    for (unsigned i=0;i<1000;++i) assert(!read());
    stop.store(true);
    retiring.join();
    const auto sequence=producerStamp.sequence;
    now=2000;
    nx769j_producer_record(10,10,31,1,102);
    assert(!read() && producerStamp.sequence==sequence);
    // The pending page's CP receipt must remain available to the drain.
    nx769j_cp_record(61,10,10,31,100,19300);
    assert(gcCp.get(123,61,10)==1000 && gcCp.get(123,61,7)==1000);
#endif
#endif
}
"""


class ProducerStamp(unittest.TestCase):
    def test_bounded_and_separate_from_gc(self):
        header = (DISPLAY/'Nx769jProducerStamp.h').read_text(encoding='utf-8')
        for word in ('printf(', 'IOLog(', 'IOLock', 'IOMalloc', 'new ', 'while (', 'for ('):
            self.assertNotIn(word, CALLBACKS + header)
        cp, resident = CALLBACKS.split('#if defined(NX769J_RESIDENT_IO) && NX769J_RESIDENT_IO')
        self.assertIn('gcCp.put(', cp)
        self.assertNotIn('producerStamp', cp)
        self.assertNotIn('gcSequence', resident)
        self.assertNotIn('gcCp', resident)

    @unittest.skipUnless(CC, 'requires C++17')
    def test_retirement_clock_overlap_and_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)/'producer.cpp'
            exe = Path(tmp)/'producer.exe'
            src.write_text(STUBS + CALLBACKS + CASES, encoding='ascii')
            for resident, close in ((0,False), (1,False), (1,True)):
                with self.subTest(resident=resident, close=close):
                    subprocess.run([CC, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-pthread',
                                    *(['-DNX769J_GOP_CLIENT_CLOSE=1'] if close else []),
                                    f'-DNX769J_RESIDENT_IO={resident}', '-I', DISPLAY, src, '-o', exe],
                                   check=True)
                    subprocess.run([exe], timeout=15, check=True)


if __name__ == '__main__':
    unittest.main()
