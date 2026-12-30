"""Exercise the resident A750 worker with a mock GMU and a deterministic clock."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
GPU = ROOT / 'package/gpu'

FIXTURE = r'''
#include <cassert>
#include <cstdio>
#include <cstring>
#include <vector>
#include "Nx769jGpuVote.h"
#include "../keys/Nx769jFanPolicy.h"
#define _Static_assert static_assert
#include "../usb/Nx769jObserverUsb.h"
#undef _Static_assert
using namespace nx769j_gpu;
using thread_t = void *;
using wait_result_t = int;
using Worker = void (*)(void *, int);
static Worker run;
static unsigned gMode = 11, gVerified = 1, gStage = 0xfc, gPerformanceOwner;
static unsigned enabled = 1, starts, step, terminated, failure, badReg;
static unsigned unreadableAt, hfiReads;
static uint64_t now = 1000000000;
static std::vector<unsigned> sent;
constexpr unsigned ShengGmuCore=0, AdrenoHfiSuccess=0, AdrenoHfiInvalid=1, AdrenoHfiNoSpace=3;
constexpr unsigned KERN_SUCCESS=0, AdrenoHfiStartupSuccess=0;
constexpr unsigned kGmuSysReset=0x1f800, kGmuHfiStatus=0x1f980, kG2hInfo=0x1f992;
constexpr unsigned kGxStatus=0x1f8d0, kAoFatal=0x29;
static unsigned kGmuReg(unsigned v) {return v;}
static struct { unsigned protocol_status; } gColdResult;
static struct { unsigned enable_ifpc,enable_acd; } gVoteInputs;
static struct Table {
    unsigned gpu_count=12,bandwidth_count=7,enable_ifpc=0,acd_count=0,ddr_count=3,ddr_wait_mask=7;
    unsigned ddr_addresses[3]={0x50004,0x50000,0x50068};
    struct {uint64_t hz; unsigned vote;} gpu[12]{};
    uint32_t ddr_data[7][3]{};
    Table() {
        gpu[1]={231000000,1}; gpu[6]={578000000,2}; gpu[11]={834000000,3};
        for (unsigned col=0; col<2; ++col) {
            ddr_data[1][col]=0x61fc87f2; ddr_data[3][col]=0x67999e66; ddr_data[6][col]=0x6d643590;
        }
        ddr_data[1][2]=ddr_data[3][2]=0x60000000; ddr_data[6][2]=0x60000004;
    }
} gStartup;
static unsigned ShengGmuPerfVote(unsigned level, unsigned *bw) {
    *bw = level == 1 ? 1 : level == 6 ? 3 : level == 11 ? 6 : 0;
    return level;
}
struct Hfi { unsigned poisoned, pending_header; };
static struct {
    unsigned poisoned;
    struct { unsigned completed,poisoned; } startup;
    Hfi hfi;
    struct {
        void *cookie;
        int read32(void *,unsigned win,unsigned reg,uint32_t *value) {
            assert(win==ShengGmuCore && gPerformanceOwner==1);
            *value = reg==kGmuHfiStatus;
            if (reg==kGmuHfiStatus && ++hfiReads==unreadableAt) *value=UINT32_MAX;
            if (reg==badReg) *value=~*value;
            return 0;
        }
    } io;
} gColdDevice;
static unsigned AdrenoHfiExchange(Hfi *h,unsigned id,const uint32_t *v,size_t n,unsigned budget,
    int (*wait)(void *),uint32_t *,size_t capacity,size_t *,uint32_t *) {
    assert(gPerformanceOwner==1 && !h->poisoned && !h->pending_header);
    assert(id==30 && n==3 && v[0]==1 && v[2]==(v[1]==11 ? 6u : v[1]==6 ? 3u : 1u));
    assert(budget==160 && wait && capacity==16);
    sent.push_back(v[1]);
    if (failure==1 && sent.size()==2) return AdrenoHfiNoSpace;
    if (failure==2 && sent.size()==2) {h->poisoned=h->pending_header=1;return 10;}
    return 0;
}
static void IODelay(unsigned us) {assert(us==10);}
static uint64_t mach_absolute_time() {return now;}
static void absolutetime_to_nanoseconds(uint64_t v,uint64_t *ns) {*ns=v;}
static bool PE_parse_boot_argn(const char *name,unsigned *out,size_t) {
    if (strcmp(name,"nx769j-gpu-display-vote")) return false;
    *out=enabled;return true;
}
static unsigned kernel_thread_start(Worker worker,void *,thread_t *t) {
    ++starts;run=worker;*t=nullptr;return 0;
}
static void thread_deallocate(thread_t) {}
static thread_t current_thread() {return nullptr;}
static void thread_terminate(thread_t) {++terminated;}
enum Closing { Open, DuringTouch, AfterLift, LateSnapshot, AtTransition, FanTail };
static Closing closing=Open;
static bool terminal;
static bool nx769j_producer_closed() {
    if (closing==AtTransition && gPerformanceOwner==1) terminal=true;
    return terminal;
}
static uint64_t nx769j_last_touch_abs() {return closing!=AtTransition && step>=13 ? 1104000000 : 0;}
static bool nx769j_producer_snapshot(uint64_t *stamp,uint64_t *jobs,uint64_t *ticks) {
    if (terminal && closing!=LateSnapshot) return false;
    if (failure==10) return false;
    if (failure>=6 && step>=14) {
        *stamp=now-(step%2)*8000000;
        *jobs=step/2;
        *ticks=*jobs*56000;
        return true;
    }
    if (step!=33) return false;
    *stamp=now;return true;
}
int nx769j_cdc_observer_status(nx_observer_usb_status *s) {
    s->state=31;s->rx_generation=7;s->kernel_heartbeat=1+step/13;
    s->peak_dC=failure>=9 ? 455 : 430;
    if (failure==11 && step>=38) s->thermal_flags=4;
    if (failure==3 && step>=15) s->thermal_flags=4;
    return 1;
}
#ifdef NX769J_FAN_AUTO
static unsigned reads;
static nx_usb_snapshot first = NX_USB_CURRENT, second = NX_USB_CURRENT;
nx_usb_snapshot nx769j_cdc_fan_sample(nx_observer_usb_status *s) {
    const auto status = reads++ == 0 ? first : second;
    if (status == NX_USB_CURRENT) nx769j_cdc_observer_status(s);
    return status;
}
#endif
#if NX769J_GPU_WAIT_RESULTS
static unsigned gesture = 1;
static uint32_t nx769j_ui_trace_active() {return gesture;}
static void nx769j_gpu_methods_tick(bool) {assert(!gPerformanceOwner || gPerformanceOwner == 2);}
#endif
namespace nx_pulse {
    static uint64_t observation;
    static uint32_t activeLevel, tachRpm;
    static nx_fan_route::Policy policy;
    #ifdef NX769J_FAN_TOUCH
    static nx_fan_route::TouchHeat heat;
    static unsigned qualifying;
    static bool waitingForFan;
    #endif
    static struct { unsigned expired; } device;
    static uint64_t nowNs() {return now;}
}
static struct { bool ok=true; bool owned() const {return ok;} } coolingDevice;
static void IOSleep(unsigned);
#ifdef NX769J_FAN_TOUCH
extern "C" unsigned nx769j_gpu_fan_demand(uint32_t, uint32_t, bool);
#endif
/* IMPLEMENTATION */
static void IOSleep(unsigned ms) {
    assert(++step<110);
    now+=ms*1000000;
    if (step==13) gPerformanceOwner=2;
    if (step==14) {assert(sent.empty());gPerformanceOwner=0;}
    if (closing!=Open) {
        if (step==30 && closing==DuringTouch) terminal=true;
        if (step==38 && (closing==AfterLift || closing==LateSnapshot || closing==FanTail)) terminal=true;
        if (step==35 && closing==DuringTouch) assert((sent==std::vector<unsigned>{11}));
        if (step==37 && closing==DuringTouch) assert((sent==std::vector<unsigned>{11,1}));
        if (step==38 && (closing==AfterLift || closing==LateSnapshot))
            assert((sent==std::vector<unsigned>{11}));
#ifdef NX769J_FAN_TOUCH
        if (closing==FanTail && step==38) assert(nx_pulse::heat.current(now/1000000,7));
        if (closing==FanTail && step==39) assert(!nx_pulse::heat.current(now/1000000,7));
#endif
        if (step==42) {
            assert(terminal);
            if (closing==AtTransition || closing==FanTail) assert(sent.empty());
            else assert((sent==std::vector<unsigned>{11,1}));
            requestVoteStop();
        }
        return;
    }
#ifdef NX769J_FAN_TOUCH
    if (failure>=9) {
        // The animation can keep a live request for the sampler. It
        // cannot produce a GMU transition while Hall proof is missing.
        assert(sent.empty());
        if (step==35) assert(nx_pulse::heat.current(now/1000000,7));
        if (step==42) assert(nx_pulse::heat.current(now/1000000,7)==(failure==9));
        if (step==95 && failure==9) assert(nx_pulse::heat.current(now/1000000,7));
        if (step==96) {
            assert(!nx_pulse::heat.current(now/1000000,7));
            requestVoteStop();
        }
        return;
    }
#endif
    if (failure>=6) {
        // Last movement at poll 13. The original 180 ms expires at poll
        // 36, the 650 ms limit at 95. A power cap applies on the next poll.
        if (step==38) {
            assert((sent==std::vector<unsigned>{11}));
            if (failure==7) nx_pulse::observation=(1000ULL<<16)|3637;
            if (failure==8) requestVoteStop();
        }
        if (step==39 && failure==7) {
            assert((sent==std::vector<unsigned>{11,6}));
            nx_pulse::observation=(1000ULL<<16)|3737;
        }
        if (step==95 && failure==6) assert((sent==std::vector<unsigned>{11}));
        if (step==96) {
            assert((sent==std::vector<unsigned>{11,6}));
            requestVoteStop();
        }
    } else if (step==70 || (step==15 && failure==4)) requestVoteStop();
}
static void thermalRecovery() {
    for (int trip : {550,600}) {
        const bool hot = trip == 600;
        const unsigned cap = hot ? Vote::Floor : Vote::Render;
        const int release = hot ? 550 : 520;
        for (bool validTrip : {true,false}) {
            for (unsigned fault : {0u,1u,2u}) {
                Vote v;
                assert(!v.supervised(1000000,7,1,true));
                assert(v.supervised(101000000,7,2,true));
                assert(v.supervised(110000000,7,3,validTrip) == validTrip);
                assert(v.target(0,0,trip,validTrip && !hot ? 3800 : 0)
                       == (validTrip ? cap : Vote::Floor));
                // A bad status, a generation change and a stalled heartbeat
                // can each leave plausible low temperatures in the snapshot.
                if (fault == 0) assert(!v.supervised(120000000,7,4,false));
                if (fault == 1) assert(!v.supervised(120000000,8,4,true));
                if (fault == 2) assert(!v.supervised(310000001,7,3,true));
                assert(v.target(0,0,500,0) == Vote::Floor);
                assert(!v.supervised(410000000,9,5,true));
                assert(v.target(0,0,500,0) == Vote::Floor);
                assert(v.supervised(500000000,9,6,true));
                assert(v.target(0,0,release+10,3800) == cap);
                assert(v.target(0,0,release,3800) == cap);
                assert(v.target(0,0,release-1,3800) == (hot ? Vote::Render : Vote::Touch));
                assert(v.target(0,0,519,3800) == Vote::Touch);
            }
        }
    }
}
static void animation() {
    // R337 gesture 337004, adjacent observed retirements on swaps 107–109.
    const ProducerSample a{213365367000ULL,113,7977750};
    const ProducerSample b{213382128000ULL,114,8034415};
    const ProducerSample c{213400303000ULL,115,8114780};
    auto fresh=[] {
        Vote v;
        assert(!v.supervised(213320000000ULL,7,10,true));
        assert(v.supervised(213360000000ULL,7,11,true));
        assert(v.transition(Vote::Touch,[](unsigned level) {
            assert(level==11);return Vote::Accepted;
        }));
        return v;
    };
    auto v=fresh();
    assert(v.target(0,159120000,467,3687,a)==11);
    assert(v.target(0,175881000,467,3687,b)==11);
    assert(v.target(12488000,188369000,467,3687,b)==11);
    assert(v.target(0,194056000,467,3687,c)==11);
    auto t=v;
    assert(t.target(31999999,226055999,467,3687,c)==11);
    assert(t.target(32000000,226056000,467,3687,c)==6);
    // A deferred transition leaves the old ACK in place. Fresh samples
    // cannot independently restore a revoked tail.
    assert(t.current==11 && t.target(0,227000000,467,3687,{213432403000ULL,116,8179780})==6);
    t=v; assert(t.target(0,649999999,467,3687,c)==11);
    assert(t.target(0,650000000,467,3687,c)==6);
    assert(t.target(250000000,650000000,467,3687,c)==1);
    t=fresh();
    assert(t.target(0,175881000,467,3687,b)==11);
    assert(t.target(0,194056000,467,3687,c)==6); // One sample before release.
    t=v; t.current=6; assert(t.target(0,194056000,467,3687,c)==6);
    t=v; assert(t.target(0,UINT64_MAX,467,3687,c)==6);
    for (auto mv : {0u,3600u,3601u,3637u,3650u,3651u,4650u,4651u}) {
        t=v;
        const unsigned expected=mv<=3600 || mv>4650 ? 1u : mv<=3650 ? 6u : 11u;
        assert(t.target(0,194056000,467,mv,c)==expected);
        if (expected!=11) assert(t.target(0,195056000,467,3687,c)==6);
    }
    t=v; assert(t.target(0,194056000,550,3687,c)==6);
    assert(t.target(0,195056000,519,3687,c)==6);
    t=v; assert(t.target(0,194056000,600,3687,c)==1);
    assert(t.target(0,195056000,550,3687,c)==1);
    t=v; assert(!t.supervised(213400304000ULL,8,1,true));
    assert(t.target(0,194056000,467,3687,c)==1);
    t=v; assert(!t.supervised(213560000001ULL,7,11,true));
    assert(t.target(0,354000000,467,3687,c)==1);
    t=v; assert(!t.supervised(213400304000ULL,7,12,false));
    assert(t.target(0,194056000,467,3687,c)==1);
    for (auto bad : std::vector<ProducerSample>{
            {},a,{c.observedNs+1,115,c.ticks+56000},{c.observedNs,116,c.ticks+56000},
            {c.observedNs+32000000,116,c.ticks+56000},{c.observedNs+17000000,116,c.ticks},
            {c.observedNs+17000000,116,c.ticks-1},{c.observedNs+17000000,116,c.ticks+19199},
            {c.observedNs+17000000,116,c.ticks+614401}}) {
        t=v;
        assert(t.target(0,227000000,467,3687,bad)==6);
    }
}
int main() {
    thermalRecovery();
    animation();
#ifdef NX769J_FAN_AUTO
    for (auto a : {NX_USB_INVALID, NX_USB_PUBLISHING, NX_USB_CURRENT})
        for (auto b : {NX_USB_INVALID, NX_USB_PUBLISHING, NX_USB_CURRENT}) {
            first = a; second = b; reads = 0;
            nx_observer_usb_status s{};
            bool retried = true;
            const bool valid = voteSample(s, retried);
            assert(retried == (a == NX_USB_PUBLISHING));
            assert(reads == 1u + retried);
            assert(valid == ((retried ? b : a) == NX_USB_CURRENT));
            assert(s.peak_dC == (valid ? 430 : 0));
        }
#endif
#if NX769J_GPU_WAIT_RESULTS
    TouchVotes summary{};
    summary.record(100,0,true,true,true,3737,11,11);
    summary.record(200,0,true,false,false,0,1,1);
    summary.record(300,0,false,true,false,0,1,1);
    summary.record(400,0,false,true,true,0,1,6);
    assert(summary.low==2 && summary.render==1 && summary.touch==1);
    assert(summary.retries==2 && summary.invalid==1 && summary.heartbeat==1);
    assert(summary.supply==1 && summary.deferred==1);
    gesture = 2;
    summary.record(500,0,false,true,true,3740,11,11);
    assert(summary.start==500 && summary.id==2 && summary.touch==1 && !summary.retries);
    summary.record(600,DisplayVote::TouchNs,false,true,true,3740,6,6);
    assert(!summary.start && !summary.touch);
#endif
    auto &p=nx_pulse::policy;
    nx_pulse::observation=(1000ULL<<16)|3737;
    assert(nx769j_gpu_supply_mv(430)==3737 && !nx769j_gpu_supply_mv(450));
#ifdef NX769J_FAN_TOUCH
    assert(nx769j_gpu_fan_demand(2,45,true));
    assert(!nx769j_gpu_fan_demand(2,45,false));
    nx_pulse::qualifying=1;
    assert(!nx769j_gpu_supply_mv(450) && !nx769j_gpu_fan_demand(2,46,true));
    assert(!nx769j_gpu_supply_mv(449) && !nx769j_gpu_fan_demand(2,46,true));
    nx_pulse::qualifying=0;
    nx_pulse::observation=(1000ULL<<16)|3600;
    assert(!nx769j_gpu_supply_mv(450) && !nx769j_gpu_fan_demand(2,47,true));
    nx_pulse::observation=(1000ULL<<16)|3737;
#endif
    nx_pulse::activeLevel=3; assert(!nx769j_gpu_supply_mv(450));
    nx_pulse::tachRpm=11500; assert(nx769j_gpu_supply_mv(450)==3737);
    nx_pulse::device.expired=1;assert(!nx769j_gpu_supply_mv(430));nx_pulse::device.expired=0;
    coolingDevice.ok=false;assert(!nx769j_gpu_supply_mv(430));coolingDevice.ok=true;
    assert(!supplyMv(nx_pulse::observation,7501,450,3,11500));
    assert(!supplyMv(nx_pulse::observation,999,450,3,11500));
    assert(!supplyMv((1000ULL<<16)|3600,1100,450,3,11500));
    assert(!supplyMv((1000ULL<<16)|4651,1100,450,3,11500));
    assert(!supplyMv(nx_pulse::observation,1100,450,3,3999));
    assert(!supplyMv(nx_pulse::observation,1100,450,3,30000));
    Vote v;
    assert(!v.supervised(1,0,11,true) && v.supervised(100000001,0,12,true));
    assert(v.target(0,179999999,549,3687)==11 && v.target(0,180000000,549,3687)==6);
    assert(v.target(250000000,UINT64_MAX,549,3687)==1);
    assert(v.target(0,0,550,3687)==6 && v.target(0,0,600,3687)==1);
    assert(v.target(0,0,550,3687)==1 && v.target(0,0,549,3687)==6);
    assert(v.target(0,0,519,3687)==11 && v.target(0,0,519,3650)==6);
    assert(!v.supervised(300000002,0,12,true) && v.target(0,0,490,3687)==1);
    assert(!v.supervised(310000002,0,13,true) && v.supervised(410000002,0,14,true));
    assert(!v.supervised(420000002,1,15,true) && !v.supervised(430000002,1,UINT32_MAX,true));
    assert(!v.supervised(440000002,1,16,true) && !v.supervised(450000002,1,17,false));
    gColdDevice.startup.completed=1;
    // An all-ones read has the ready bit set, even when the whole status
    // word is unavailable. Reject it before or after an exchange.
    gPerformanceOwner=1;
    for (unreadableAt=1; unreadableAt<=2; ++unreadableAt) {
        hfiReads=0;
        sent.clear();
        Vote test;
        VoteExchange exchange{};
        assert(!test.transition(11,[&](unsigned value) {return exchange.send(value);}));
        assert(!test.current && sent.size()==unreadableAt-1);
        assert(!test.transition(1,[&](unsigned value) {return exchange.send(value);}));
        assert(sent.size()==unreadableAt-1);
    }
    sent.clear();
    unreadableAt=0;
    gPerformanceOwner=0;
    for (enabled=0; enabled<3;enabled+=2) nx769j_resident_gpu_vote_start(nx769j_gpu_supply_mv);
    enabled=1;
    nx769j_resident_gpu_vote_start(nullptr);
    gStartup.ddr_data[6][2]^=8;nx769j_resident_gpu_vote_start(nx769j_gpu_supply_mv);gStartup=Table();
    gStartup.gpu[6].hz++;nx769j_resident_gpu_vote_start(nx769j_gpu_supply_mv);gStartup=Table();
    gStartup.ddr_data[3][1]--;nx769j_resident_gpu_vote_start(nx769j_gpu_supply_mv);gStartup=Table();
    gStartup.enable_ifpc=1;nx769j_resident_gpu_vote_start(nx769j_gpu_supply_mv);gStartup=Table();
    assert(!starts && nx769j_resident_gpu_vote_stop());
    for (failure=0; failure<9; ++failure) {
        step=0; now=1000000000; gVoteState=Off; sent.clear();
        gColdDevice.hfi={};badReg=failure==5 ? 0x23b05 : 0;
        nx769j_resident_gpu_vote_start(nx769j_gpu_supply_mv);
        nx769j_resident_gpu_vote_start(nx769j_gpu_supply_mv);
        assert(run && starts==failure+1);
        run(nullptr,0);
        assert(terminated==starts && !gPerformanceOwner);
        if (failure==5) assert(sent.empty() && !nx769j_resident_gpu_vote_stop());
        else if (failure==2) assert((sent==std::vector<unsigned>{11,6}) && !nx769j_resident_gpu_vote_stop());
        else {
            if (failure==3 || failure==4 || failure==8) assert((sent==std::vector<unsigned>{11,1}));
            else assert((sent==std::vector<unsigned>{11,6,1}));
            assert(nx769j_resident_gpu_vote_stop());
        }
    }
#ifdef NX769J_FAN_TOUCH
    for (failure=9; failure<12; ++failure) {
        step=0; now=1000000000; gVoteState=Off; sent.clear();
        nx_pulse::activeLevel=nx_pulse::tachRpm=0;
        nx_pulse::heat={};
        nx769j_resident_gpu_vote_start(nx769j_gpu_supply_mv);
        run(nullptr,0);
        assert(sent.empty() && terminated==starts && nx769j_resident_gpu_vote_stop());
    }
#endif
    for (auto scenario : {DuringTouch,AfterLift,LateSnapshot,AtTransition,FanTail}) {
#ifndef NX769J_FAN_TOUCH
        if (scenario==FanTail) continue;
#else
        nx_pulse::heat={};
#endif
        closing=scenario; terminal=false;
        failure=closing==FanTail ? 9 : 6;
        step=0; now=1000000000; gVoteState=Off; sent.clear();
        nx_pulse::activeLevel=nx_pulse::tachRpm=0;
        nx769j_resident_gpu_vote_start(nx769j_gpu_supply_mv);
        run(nullptr,0);
        assert(terminated==starts && !gPerformanceOwner && nx769j_resident_gpu_vote_stop());
    }
    p.fail(); assert(!nx769j_gpu_supply_mv(430));
}
'''


class ResidentVoteTest(unittest.TestCase):
    def test_worker(self):
        cxx = os.environ.get('CXX') or shutil.which('clang++') or shutil.which('g++')
        if not cxx:
            self.skipTest('C++ compiler required')
        source = (GPU/'GpuPower.cpp').read_text(encoding='utf-8')
        keys = (GPU.parent/'keys/Nx769jKeys.cpp').read_text(encoding='utf-8')
        worker = source[source.index('using Vote = nx769j_gpu::ResidentVote;'):
                        source.index('#endif\nvoid worker(')]
        lifecycle = source[source.index('extern "C" void nx769j_resident_gpu_vote_start('):
                           source.rindex('#endif')]
        start = keys.index('extern "C" unsigned nx769j_gpu_supply_mv(')
        supply = keys[start:keys.index('#endif\n\nextern "C" void\nnx769j_keys_start', start)]
        clock = source[source.index('#if defined(NX769J_GPU_CLOCK_AUDIT)'):
                       source.index('#ifdef NX769J_RESIDENT_IO\n#include "Nx769jGpuVote.h"')]
        code = FIXTURE.replace('/* IMPLEMENTATION */', clock + worker + lifecycle + supply)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path/'worker.cpp').write_text(code, encoding='utf-8')
            cooling = ['-DNX769J_FAN_AUTO=1', '-DNX769J_GPU_WAIT_RESULTS=1']
            fan = cooling + ['-DNX769J_FAN_TOUCH=1']
            for flags in ([], cooling, fan, fan + ['-DNX769J_GPU_CLOCK_AUDIT=1']):
                subprocess.run([cxx, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                                *flags, '-I', str(GPU), 'worker.cpp', '-o', 'worker.exe'],
                               cwd=path, check=True, timeout=60)
                output = subprocess.check_output([str(path/'worker.exe')], cwd=path, text=True, timeout=10)
                tails = [line for line in output.splitlines() if line.startswith('NX769J GTAIL ')]
                self.assertEqual(tails, [] if not flags else [
                    'NX769J GTAIL id=2 us=1288000 ms=472 polls=59 exit=6',
                    'NX769J GTAIL id=2 us=1288000 ms=16 polls=2 exit=6',
                    'NX769J GTAIL id=2 us=1288000 ms=16 polls=2 exit=1',
                    'NX769J GTAIL id=2 us=1288000 ms=16 polls=2 exit=1',
                    'NX769J GTAIL id=2 us=1288000 ms=16 polls=2 exit=1'])


if __name__ == '__main__':
    unittest.main()
