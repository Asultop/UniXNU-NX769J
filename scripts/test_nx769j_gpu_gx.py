"""Replay the board's actual GX startup against a fault-injecting GMU bus."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT/'package/gpu/GpuPower.cpp'

HARNESS = r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstddef>
constexpr unsigned ShengGmuCore=0, ShengGmuGpu=3, GPB_WIN_GPUCC=0, GPB_CC_GX_GDSCR=0;
constexpr unsigned Ack=1u<<31, Fault=1u<<23, Request=1u<<30, AdrenoHfiSuccess=0;
constexpr uint32_t kGmuReg(uint32_t d) { return d*4-0x6a000; }
static uintptr_t gVa[1]{};
static unsigned failAt, op, requests, clears, polls, votes, delays, debugReads, ackAfter;
static bool badHfi, badBw, missingIo, stale, lost, fault, stuck, badGx;
static void stage(unsigned) {}
static void line(const char *,...) {}
static void IODelay(unsigned us) { assert(us==100); ++delays; }
static unsigned ShengGmuPerfVote(unsigned p, unsigned *bw) {
    assert(p==1);
    *bw=badBw?6:1;
    return 1;
}
struct ShengGmuIo {
    void *cookie=nullptr;
    int barrier(void *) { return ++op==failAt; }
    int read32(void *,unsigned,size_t,uint32_t *);
    int write32(void *,unsigned,size_t,uint32_t);
};
static struct { ShengGmuIo io; unsigned hfi; } gColdDevice{};
static unsigned AdrenoHfiExchange(unsigned *,unsigned id,const uint32_t *payload,size_t n,
        unsigned limit,int (*wait)(void *),uint32_t *,size_t cap,size_t *,uint32_t *error) {
    assert(id==30 && n==3 && payload[0]==1 && payload[1]==1 && limit==1000 && wait && cap==16);
    ++votes;
    if(badHfi)*error=5;
    return 0;
}
// GX_CODE
int ShengGmuIo::write32(void *,unsigned w,size_t at,uint32_t value) {
    assert(w==ShengGmuCore);
    if(++op==failAt)return 1;
    if(at==kG2hClr) {
        if(!clears)assert(value==UINT32_MAX);
        else assert(value==Ack && requests==1);
        ++clears;
    } else if(at==kH2gSet) {
        assert(value==Request && votes==1 && !requests && clears==1);
        ++requests;
    } else assert(at==kG2hMask && value==~Fault);
    return 0;
}
int ShengGmuIo::read32(void *,unsigned w,size_t at,uint32_t *out) {
    if(w==ShengGmuGpu) { ++debugReads; *out=1; return 0; }
    assert(w==ShengGmuCore);
    if(++op==failAt)return 1;
    if(at==kGxStatus) *out=requests&&!badGx?0:3;
    else {
        assert(at==kG2hInfo);
        if(!requests)*out=stale?Ack:0;
        else if(clears==2)*out=stuck?Ack:0;
        else {
            ++polls;
            if(missingIo)return 1;
            *out=lost?UINT32_MAX:fault?(Ack|Fault):polls>=ackAfter?Ack:0;
        }
    }
    return 0;
}
static void setup() {
    failAt=op=requests=clears=polls=votes=delays=debugReads=0;
    ackAfter=3;
    badHfi=badBw=missingIo=stale=lost=fault=stuck=badGx=false;
}
int main() {
    setup();
    assert(gpuOn() && votes==1 && requests==1 && polls==3 && delays==2 && clears==2 && debugReads==2);
    const unsigned count=op;
    setup();missingIo=true;
    assert(!gpuOn() && !debugReads);
    setup();lost=true;assert(!gpuOn() && !debugReads);
    setup();badBw=true;assert(!gpuOn() && !votes && !requests);
    setup();badHfi=true;assert(!gpuOn() && !requests);
    setup();stale=true;assert(!gpuOn() && !requests);
    setup();stuck=true;assert(!gpuOn() && !debugReads);
    setup();fault=true;assert(!gpuOn() && !debugReads);
    setup();badGx=true;assert(!gpuOn() && !debugReads);
    setup();ackAfter=100;assert(gpuOn() && polls==100);
    setup();ackAfter=101;assert(!gpuOn() && polls==100 && !debugReads);
    for(unsigned i=1;i<=count;++i) {
        setup();failAt=i;
        assert(!gpuOn() && !debugReads);
    }
    std::printf("PASS %u GX transactions, including %u individual I/O faults\n",count+11,count);
}
'''


class GxStartup(unittest.TestCase):
    def test_startup_faults(self):
        source = SOURCE.read_text()
        body = source[source.index('constexpr uint32_t kG2hClr'):source.index('// After startup one worker')]
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d/'gx.cpp').write_text(HARNESS.replace('// GX_CODE', body))
            flags = ['-std=c++17', '-Wall', '-Wextra', '-Werror', '-O1', '-UNDEBUG']
            if os.environ.get('NX769J_DRIVER_SANITIZERS') == '1':
                flags += ['-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie']
            subprocess.run([os.environ.get('CXX', 'c++'), *flags, 'gx.cpp', '-o', 'gx'],
                           cwd=d, check=True, timeout=30)
            subprocess.run([d/'gx'], cwd=d, check=True, timeout=5)


if __name__ == '__main__':
    unittest.main()
