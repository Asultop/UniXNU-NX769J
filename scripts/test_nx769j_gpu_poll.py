"""Exercise method 6 with the pinned driver loop and a deterministic clock."""
import io
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
FLAG = 'NX769J_GPU_POLL_BACKOFF'
TARGET = dict(UNIXNU_DEVICE=str(ROOT), XNU_RESIDENT_IO='1', UNIXNU_IPSW_BUILD='24A446')


def builder():
    fake = SimpleNamespace(IOS_VERSION='27.0', TRIPLE='test', check_object=None)
    with patch.dict(os.environ, TARGET), patch.object(sys, 'path', sys.path[:]), \
            patch.dict(sys.modules, kernel_target=fake):
        return runpy.run_path(str(ROOT/'scripts/build-nx769j-gpu.py'))


HOST = r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <algorithm>
#include "Nx769jGpuPoll.h"
using IOReturn=int;
enum {kIOReturnSuccess, kIOReturnTimeout, kIOReturnNotReady, kIOReturnBadArgument};
enum {LockWaited, LockHeld, LockSince, LockPauses, LockExtended, LockClockWords};
struct NativeAdrenoAbiWaitFence {uint64_t fence, timeout_ns;};
struct NativeAdrenoRingClock {void *cookie; uint64_t (*now_us)(void *); int (*idle)(void *);};
struct {NativeAdrenoRingClock clock;} g;
struct Result {uint64_t elapsed, pauses, checks, longer; int status;};
static uint64_t now, ready, checks, stop, maxPause, firstCheck, secondCheck, native_adreno_wait_outer[5];
static bool held;
static uint64_t clockUs(void *) {return now;}
static void IODelay(unsigned us) {
    assert(!held && us && us<=80);
    maxPause=std::max(maxPause,uint64_t(us));
    now+=us;
}
static int idle(void *) {IODelay(20); return 0;}
static int foreign(void *) {IODelay(20); return now>=stop;}
namespace nx769j_gpu {
static NativeAdrenoRingClock commandClock() {return {nullptr,clockUs,idle};}
}
static bool fencePending(uint64_t f) { assert(!held); return f==7 && now<ready; }
static void lockTimed(uint64_t *) {assert(!held);held=true;}
static void unlockTimed(uint64_t *) {assert(held);held=false;}
struct Core {
    int dispatch(int, NativeAdrenoAbiWaitFence *poll,size_t,void *,size_t,NativeAdrenoRingClock *) {
        assert(held && poll->timeout_ns==0);
        if(++checks==1)firstCheck=now;
        if(checks==2)secondCheck=now;
        if(poll->fence!=7)return kIOReturnBadArgument;
        return now<ready?kIOReturnTimeout:kIOReturnSuccess;
    }
} core;
struct Connection {bool live_; Core *core_;} client{true,&core};
static Result run(bool trial,uint64_t done,uint64_t budget,uint64_t f=7,uint64_t abort=0,
                  bool mailbox=false) {
    g.clock=nx769j_gpu::commandClock();
    if(abort)g.clock.idle=foreign;
    now=checks=maxPause=firstCheck=secondCheck=0;
    native_adreno_wait_outer[2]=0; ready=done;stop=abort;
    uint64_t local[LockClockWords]{}, *lockWait=mailbox?nullptr:local;
    auto connection=&client;
    int method=6,status=-1;
    void *output=nullptr;
    size_t output_size=0;
    NativeAdrenoAbiWaitFence in{f,budget*1000};
    void *input=&in;
    if (trial) {
@TRIAL@
    } else {
@CONTROL@
    }
    assert(!held && (client.live_?checks>0:!checks));
    if(trial && !mailbox)assert(local[LockPauses]==native_adreno_wait_outer[2]);
    return {now,native_adreno_wait_outer[2],checks,local[LockExtended],status};
}
int main() {
    unsigned maxExtra=0;
    for(unsigned done=0;done<=12000;++done) {
        auto a=run(false,done,20000), b=run(true,done,20000);
        assert(a.status==0 && b.status==0 && b.checks==1 && b.elapsed>=done);
        assert(b.elapsed>=a.elapsed && b.elapsed-a.elapsed<=60);
        maxExtra=std::max(maxExtra,unsigned(b.elapsed-a.elapsed));
        if(done<=500)assert(a.pauses==b.pauses && a.elapsed==b.elapsed && !b.longer);
    }
    for(unsigned budget=0;budget<=1000;++budget) {
        auto a=run(false,1005,budget), b=run(true,1005,budget);
        assert(a.status==b.status && a.elapsed==b.elapsed && a.pauses==b.pauses && !b.longer);
    }
    assert(run(true,300,20000,0).status==kIOReturnBadArgument && now==0);
    assert(run(true,100000,20000,7,700).status==kIOReturnTimeout && now==700 && maxPause==20);
    assert(run(true,10000,20000,7,0,true).status==0 && maxPause==20);
    assert(run(true,100000,76543).status==kIOReturnTimeout && now==76543);
    assert(firstCheck==50000 && secondCheck==75000);
    client.live_=false;
    assert(run(true,2400,10000).status==kIOReturnNotReady);
    client.live_=true;
    for(unsigned done:{500u,1000u,3000u,5000u,10000u}) {
        auto a=run(false,done,20000),b=run(true,done,20000);
        if(done>=3000)assert(b.pauses*2<a.pauses);
        std::printf("%u us -> %llu/%llu pauses, %llu extended\n",done,
                (unsigned long long)a.pauses,(unsigned long long)b.pauses,(unsigned long long)b.longer);
    }
    assert(maxExtra==60);
    std::printf("12001 readiness and 1001 short timeout cases passed, max nominal extra %u us\n",maxExtra);
}
'''


class PendingPoll(unittest.TestCase):
    def test_resident_switch(self):
        build = builder()
        with patch.dict(os.environ, TARGET):
            os.environ.pop(FLAG, None)
            self.assertFalse(build['resident_gpu_option'](FLAG))
            os.environ[FLAG] = '1'
            self.assertTrue(build['resident_gpu_option'](FLAG))
            for bad in ({FLAG: 'auto'}, {'UNIXNU_IPSW_BUILD': '20F66'}, {'XNU_RESIDENT_IO': '0'}):
                with self.subTest(bad=bad), patch.dict(os.environ, bad):
                    with self.assertRaisesRegex(ValueError, FLAG):
                        build['resident_gpu_option'](FLAG)
        self.assertIn(FLAG, (ROOT/'scripts/build-nx769j-gpu.py').read_text(encoding='utf-8'))

    def test_real_pending_loop(self):
        if not os.environ.get('NX769J_GPU_TREE'):
            self.skipTest('set NX769J_GPU_TREE to the resolved 24A446 tree')
        tree = Path(os.environ['NX769J_GPU_TREE'])
        repo = (tree/'components.toml').resolve().parent/'drivers/Adreno740'
        pin = json.loads((ROOT/'scripts/data/nx769j-adreno-inputs.json').read_text())['historical_r272']['adreno740_revision']
        raw = subprocess.check_output(['git', '-C', repo, 'archive', '--format=tar', pin])
        cc = os.environ.get('CXX') or shutil.which('clang++') or shutil.which('g++')
        if not cc:
            self.skipTest('host C++ compiler required')
        build = builder()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, TARGET):
            source = HOST
            for enabled, tag in ((False, '@CONTROL@'), (True, '@TRIAL@')):
                path = Path(tmp)/str(int(enabled))
                with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
                    archive.extractall(path, filter='data')
                build['patch_historical_adreno'](path, False, True, poll_backoff=enabled)
                text = (path/'NativeAdrenoPublish.cpp').read_text()
                start = text.index('NativeAdrenoAbiWaitFence poll{};')
                end = text.index('if(status==kIOReturnSuccess && poll.fence', start)
                source = source.replace(tag, text[start:end])
            src, exe = Path(tmp)/'pending.cpp', Path(tmp)/'pending.exe'
            src.write_text(source)
            subprocess.run([cc, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2',
                            *shlex.split(os.getenv('CXXFLAGS', '')), '-UNDEBUG',
                            '-I', ROOT/'package/gpu', src, '-o', exe], check=True, timeout=60)
            subprocess.run([exe], check=True, timeout=15)


if __name__ == '__main__':
    unittest.main()
