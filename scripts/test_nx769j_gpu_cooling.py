"""Run the real key sampler, supply gate and fan controller against a mock PMIC."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

PACKAGE = Path(__file__).resolve().parents[1] / 'package'

HOST = r'''
#include <cassert>
#include <initializer_list>
#define NX769J_FAN_TOUCH 1
#define NX769J_FAN_AUTO 1
#define _Static_assert static_assert
#include "usb/Nx769jObserverUsb.h"
#include "keys/Nx769jFanPolicy.h"
#include "keys/Scpq.h"
#include "keys/Nx769jCoolingOwner.h"
#include "gpu/Nx769jGpuVote.h"
using thread_call_param_t = void *;
template<class... T> void IOLog(const char *, T...) {}
static constexpr uint64_t ms=1000000, touch=235493*ms;
static uint64_t now, mappingDelay, readDelay, enqueueDelay;
static unsigned reads, starts, enqueued, voltage;
static unsigned probes, lastIndex;
static bool retryStable;
static void nx769j_cooling_sample(unsigned n,int stable) {
    ++probes; lastIndex=n; retryStable=stable;
}
static bool collapse;
static nx_observer_usb_status status;
static uint64_t nx769j_last_touch_abs() { return touch; }
static void absolutetime_to_nanoseconds(uint64_t t, uint64_t *ns) { *ns=t; }
nx_usb_snapshot nx769j_cdc_fan_sample(nx_observer_usb_status *s) {
    *s=status; return NX_USB_CURRENT;
}
static bool nx769j_supervised_data() { return true; }
extern "C" unsigned nx769j_gpu_supply_mv(int);
namespace nx_pulse {
static nx_fan_route::TouchHeat heat;
static nx_fan_route::Policy policy;
static bool waitingForFan;
static unsigned activeLevel, qualifying, tachRpm, halted, admitted=1, checks, collisions, controller;
static uint64_t observation;
static uint64_t nowNs() { return now; }
static bool bindHardware() { now+=mappingDelay; return true; }
static void thread_call_enter(unsigned) { ++enqueued; now+=enqueueDelay; }
static void stopped(const char *,int) { assert(false); }
struct Bus { static bool observed(nx_observer_usb_status &s) { s=status; return true; } };
static struct {
    unsigned expired, generation, failedRegister;
    uint64_t seen;
    bool refresh() { return true; }
} device;
static struct {
    bool running, attempted, restored;
    unsigned step;
    struct {
        unsigned falling,rising,last,start,gap,breaks,skipped,periods,covered;
        unsigned rpm() const { return 10671; }
    } edges;
    void reset() {}
    bool inspect() { return true; }
    bool start(unsigned level) {
        assert(level==3 && qualifying && !activeLevel && !tachRpm);
        assert(!nx769j_gpu_supply_mv(449) && !nx769j_gpu_supply_mv(451));
        ++starts; running=true; return true; // simulate completion of Hall qualification
    }
} control;
@CONTROLLER@
}
static struct {
    bool owned() const { return !nx_pulse::halted && nx_pulse::admitted; }
    bool supply(unsigned &mv, nx769j_scpq::Snapshot &s) const {
        ++reads; now+=readDelay; mv=voltage;
        s.path=0xe2; s.usb=0x29; s.plug=0x20; s.batifRt=0; s.usbinRt=collapse?3:1;
        return true;
    }
} coolingDevice;
@SAMPLER@
@SUPPLY@
using namespace nx_pulse;
static void pulse(unsigned offset) {
    now=touch+offset*ms;
    ++status.kernel_heartbeat;
    heat.observe(now/ms,status.rx_generation,status.kernel_heartbeat,true);
}
static void reset() {
    heat={}; policy={}; device={}; control={}; status={};
    activeLevel=qualifying=tachRpm=halted=reads=starts=enqueued=0;
    mappingDelay=readDelay=enqueueDelay=0; voltage=3936; collapse=false;
    status.state=31; status.rx_generation=7; status.kernel_heartbeat=4; status.peak_dC=459;
    observation=(231804ULL<<16)|3986;
    heat.observe(touch/ms-100,7,4,true);
    pulse(0);
}
static void first() {
    sampleTouchCooling(); assert(reads==1 && enqueued==1 && heat.first==observation);
    regulate(nullptr,nullptr); assert(policy.hot==1 && !starts && !nx769j_gpu_supply_mv(459));
    pulse(100); pulse(200); sampleTouchCooling(); assert(reads==1);
    now=touch+249*ms; sampleTouchCooling(); assert(reads==1);
}
static void second() {
    now=touch+250*ms; sampleTouchCooling();
    assert(reads==2 && enqueued==2 && !starts && !heat.first);
    assert(!nx769j_gpu_supply_mv(459));
}
int main() {
    reset(); first(); second(); regulate(nullptr,nullptr);
    assert(starts==1 && activeLevel==3 && tachRpm==10671 && nx769j_gpu_supply_mv(459)==3936);
    // No touch sample, changed generation, replaced power sample or old demand.
    reset(); pulse(100); pulse(200); sampleTouchCooling(); assert(!reads);
    reset(); first(); ++status.rx_generation; pulse(300); pulse(400); sampleTouchCooling(); assert(reads==1);
    reset(); first(); ++observation; now=touch+250*ms; sampleTouchCooling(); assert(reads==1);
    reset(); first(); now=touch+351*ms; sampleTouchCooling(); assert(reads==1);
    reset(); first(); heat.observe(now/ms,7,7,false); now=touch+250*ms; sampleTouchCooling(); assert(reads==1);
    reset(); first(); for(unsigned i=300;i<=600;i+=100) pulse(i);
    now=touch+650*ms; sampleTouchCooling(); assert(reads==1);
    reset(); first(); readDelay=101*ms; second(); regulate(nullptr,nullptr); assert(!starts);
    reset(); first(); collapse=true; second(); regulate(nullptr,nullptr); assert(!starts);
    for (auto mv : {3600u,4651u}) {
        reset(); first(); voltage=mv; second(); regulate(nullptr,nullptr); assert(!starts);
    }
    // Recheck on the actual controller thread, including a late hardware map.
    for (unsigned fault=0;fault<7;++fault) {
        reset(); first(); second();
        if (fault==0) ++status.rx_generation;
        if (fault==1) status.peak_dC=449;
        if (fault==2) status.peak_dC=550;
        if (fault==3) heat.observe(now/ms,7,8,false);
        if (fault==4) now=touch+351*ms;
        if (fault>=5) {
            for(unsigned i=300;i<=600;i+=100) pulse(i);
            if (fault==5) now=touch+650*ms;
            else mappingDelay=50*ms;
        }
        regulate(nullptr,nullptr); assert(!starts && !policy.running);
    }
    reset(); first(); second(); policy.stopped=touch/ms-19999+250;
    regulate(nullptr,nullptr); assert(!starts);
    // A delayed touch request cannot use periodic admission. A genuinely
    // periodic sample still uses the original controller checks.
    reset(); policy.hot=1; sampleTouchCooling(); now=touch+650*ms;
    regulate(nullptr,nullptr); assert(!starts);
    const auto old=observation;
    heat.measured(old+(1ULL<<16),7,touch+800*ms,false);
    assert(!heat.mayStart(old,7,459,now));
    nx769j_scpq::Snapshot regular{};
    unsigned mv=0;
    assert(coolingDevice.supply(mv,regular));
    now+=ms; periodic(40,now,mv,&regular);
    assert(heat.mayStart(observation,7,459,now));
    assert(!heat.mayStart(old,7,459,now));
    regulate(nullptr,nullptr); assert(policy.hot==1 && !starts);
    now+=5100*ms; periodic(41,now,mv,&regular); regulate(nullptr,nullptr);
    assert(starts==1 && probes==2 && lastIndex==41 && retryStable);
    // A touch sample cannot qualify the periodic retry or refresh its
    // own timestamp with the time spent reading the PMIC.
    reset(); readDelay=50*ms; sampleTouchCooling();
    assert(probes==2 && (observation>>16)==touch/ms && now==touch+50*ms);
    reset(); now=touch+10000*ms;
    const auto acquired=now;
    now+=999*ms; periodic(42,acquired,mv,&regular);
    assert(retryStable && lastIndex==42 && (observation>>16)==acquired/ms);
    policy.hot=1; now+=ms; regulate(nullptr,nullptr);
    assert(!starts && !policy.running);
    now=acquired+6501*ms;
    assert(!nx769j_gpu_supply_mv(430));
    periodic(43,now-1000*ms,mv,&regular);
    assert(!observation && !retryStable);
    periodic(44,0,mv,&regular); assert(!observation && !retryStable);
    periodic(45,now+1,mv,&regular); assert(!observation && !retryStable);
    // A fresh sample can request a late claim. It cannot be replayed
    // after claim, even if the next invocation falls inside one second.
    admitted=0;
    periodic(46,now,mv,&regular); assert(!observation && retryStable);
    admitted=1;
    periodic(47,now,mv,&regular); assert(!observation && !retryStable);
    now+=5200*ms;
    periodic(48,now,mv,&regular); assert(observation && retryStable);
    now+=5200*ms; regular.state|=0x1000;
    periodic(49,now,mv,&regular); assert(!observation && !retryStable);
    regular.state&=~0x1000;
    now+=5200*ms; enqueueDelay=1000*ms;
    periodic(50,now,mv,&regular); assert(!retryStable && lastIndex==50);
    policy.hot=1; regulate(nullptr,nullptr); assert(!starts);
    now+=5200*ms; enqueueDelay=0; mappingDelay=1000*ms;
    periodic(51,now,mv,&regular); assert(retryStable);
    policy.hot=1; regulate(nullptr,nullptr); assert(!starts);
}
'''


class CoolingTests(unittest.TestCase):
    def test_hot_pair(self):
        compiler = os.getenv('CXX') or shutil.which('clang++') or shutil.which('g++')
        if not compiler:
            self.skipTest('C++17 compiler required')
        fan = (PACKAGE / 'keys/Nx769jFanAuto.inc').read_text(encoding='utf-8')
        keys = (PACKAGE / 'keys/Nx769jKeys.cpp').read_text(encoding='utf-8')
        controller = fan[fan.index('static bool recentPower('):fan.index('static bool claimCooling(')]
        controller += fan[fan.index('static void offer('):]
        self.assertIn('nx_pulse::periodic(n, localSampleNs, localMv, powerValid ? &power : nullptr)', keys)
        sampler = keys[keys.index('static void sampleTouchCooling()\n{'):keys.index('#endif\nstatic nx_cooling::')]
        supply = keys[keys.index('extern "C" unsigned nx769j_gpu_supply_mv('):
                      keys.index('#endif\n\nextern "C" void\nnx769j_keys_start')]
        code = HOST.replace('@CONTROLLER@', controller).replace('@SAMPLER@', sampler).replace('@SUPPLY@', supply)
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'cooling.cpp'
            source.write_text(code, encoding='utf-8')
            binary = source.with_suffix('.exe')
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2',
                            *shlex.split(os.getenv('CXXFLAGS', '')), '-UNDEBUG', '-I', str(PACKAGE),
                            str(source), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
