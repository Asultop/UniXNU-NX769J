"""Check synchronous capture retirement and the NXW1 reporting channel."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PRESENTER = ROOT / 'package/display/Nx769jResidentPresenter.cpp'
PATCH = ROOT / 'patches/nativemetal/ios27/main-6e484f52/0006-verified-scanout-writer.patch'


def part(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i)]


MODEL = r'''
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include "Nx769jGopClient.h"
using IOReturn=int;
using task_t=int *;
constexpr int kIOReturnNotReady=-1,kIOReturnBadArgument=-2,kIOReturnSuccess=0;
constexpr uint32_t kNotReady=0xe00002d8,NGP_METHOD_PRESENT=1,NGP_METHOD_WAIT_SWAP=2;
struct NGPWait {uint32_t ms;};
struct NGPSwap {uint64_t sequence;};
struct SlotMapping {uint64_t address,bytes; uint32_t slot,reserved;};
using Lease=SlotMapping;
static int task,client;
static task_t compositor=&task;
static task_t current_task(){return &task;}
static nx769j_handoff::Owner nxGopOwner;
static unsigned calls, reports;
static int native_gop_handoff_call(uint32_t op,task_t,const void *in,size_t size,void *out,size_t n){
    if(op==NGP_METHOD_WAIT_SWAP)return 0;
    if(size!=8 || n!=24)return kIOReturnBadArgument;
    ++calls;
    if(*static_cast<const uint64_t *>(in)==1)return int(kNotReady);
    *static_cast<SlotMapping *>(out)={8192,4096,2,0};return 0;
}
@BOARD@
@COUNTERS@
static bool nx_display_scheduler(){return true;}
static bool nm_v2_bootarg_set(const char *s){return !strcmp(s,"nx-writer=1");}
struct Channel {
    bool truncated=false;
    uint32_t invoke(uint32_t method,const void *in,size_t n,void *out,size_t len) {
        assert(method==0x7001);
        if(n==48 && len==40)++reports;
        const auto r=nx769j_gop_client_call(&client,1,&task,in,n,out,len);
        return truncated ? 0xe00002c2u : uint32_t(r);
    }
};
struct Presenter {
    bool writerMode=false;
    uint32_t writerSample=0;
    @PAIR@
};
constexpr int NM_V2_OK=0;
static int callsToWait,firstRc,retryRc;
static unsigned budget;
static int nm_v2_fence_wait_timeout_ns(){return 987;}
static unsigned remainingWaitNs(){return ++budget;}
static int nm_v2_wait_fence(int,uint64_t value,unsigned ns){
    assert(value);
    if(!callsToWait++){assert(ns==987);return firstRc;}
    assert(ns==1);return retryRc;
}
static int run(unsigned mask) {
    struct State{int _dev=1;} state,*st=&state;
    uint64_t nxWaitedFence=0,capFence=71,submittedFence=(mask&1)?72:71;
    uint64_t tailDirectLeaseId=(mask&2)?0:13,lastAsyncSegFence=(mask&4)?70:0;
    struct Segs{unsigned count;}segs{mask&8};
    const bool tailCommitOk=!(mask&16),allSubmittedFencesRetired=!(mask&32);
    const bool tailReservationsHeld=mask&64,hasShadowedPresent=mask&128,hasAnyPresent=mask&256;
    const bool _nxSurfaceWriter=!(mask&512),hasDirectCaptureWrite=!(mask&1024);
    @WAIT@
    @REUSE@
    return wrc;
}
int main(){
    Channel c;
    Presenter p;
    p.pair(c);assert(!p.writerMode && !nx_writer::paired);
    nxWriterEnabled=true;
    p.pair(c);assert(p.writerMode && nx_writer::paired);
    NGPWait w{500};NGPSwap s{};
    assert(!nx769j_gop_client_call(&client,2,&task,&w,sizeof(w),&s,sizeof(s)));
    for(unsigned mask=0;mask<2048;++mask){
        for(int i=0;i<4;++i) {
            callsToWait=0;budget=0;firstRc=(i&1)?-1:0;retryRc=(i&2)?-2:0;
            const bool reuse=!mask && !firstRc;
            const int rc=run(mask);
            assert(rc==(reuse?0:retryRc));
            assert(callsToWait==(reuse?1:2) && budget==unsigned(!reuse));
        }
    }
    Lease lease{};
    for(unsigned i=1;i<=65;++i) {
        const auto result=p.lease(c,i,lease);
        assert(result==(i==1?kNotReady:0) && p.writerMode);
    }
    assert(reports==3 && calls==65 && lease.slot==2 && nxWriterCounts[nx_writer::Reused]==2);
    auto sample=nx_writer::sample(77);
    NxWriterReply reply{};
    assert(c.invoke(0x7001,&sample,48,&reply,39) && calls==65);
    assert(c.invoke(0x7001,&sample,47,&reply,40) && calls==65);
    p.writerSample=0;c.truncated=true;
    assert(p.lease(c,66,lease) && !p.writerMode && !nx_writer::paired && calls==66);
    callsToWait=0;budget=0;firstRc=0;retryRc=-9;
    assert(run(0)==-9 && callsToWait==2 && budget==1);
    puts("8192 capture cases passed. Handshake, sampling, staging and fallback passed.");
}
'''


class DisplayWriter(unittest.TestCase):
    def test_capture_wait_and_reporting(self):
        compiler = os.getenv('CXX') or shutil.which('clang++') or shutil.which('g++')
        if not compiler:
            self.skipTest('host C++ compiler required')
        board = PRESENTER.read_text(encoding='utf-8')
        patch = PATCH.read_text(encoding='utf-8')
        self.assertNotIn('nxDeferredWriter', patch)
        self.assertNotIn('nx769j_writer_fences', board)
        added = ''.join(s[1:] for s in patch.splitlines(True)
                        if s.startswith('+') and not s.startswith('+++'))
        code = MODEL.replace('@BOARD@',
            part(board, 'static bool nxWriterEnabled;', '#endif') +
            part(board, '// Both AGX open types', 'extern "C" void nx769j_gop_client_closed(const void *client) {'))
        code = code.replace('@COUNTERS@', part(added, 'namespace nx_writer {', '} // namespace nx_writer')+'}')
        code = code.replace('@PAIR@', part(added, '    void pair(Channel &c)', '        if (lease(c,'))
        code = code.replace('@WAIT@', part(added, 'if (nm_v2_wait_fence(st->_dev, capFence', 'const bool report ='))
        code = code.replace('@REUSE@', part(added, 'const bool report =', '    bool writerMode ='))
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'writer.exe'
            subprocess.run([compiler, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-UNDEBUG', '-DNX769J_GPU_WRITER=1', '-I', str(ROOT / 'package/gpu'),
                            '-x', 'c++', '-', '-o', str(exe)], input=code, text=True, check=True)
            subprocess.run([str(exe)], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
