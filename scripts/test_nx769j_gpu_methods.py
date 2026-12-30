"""Exercise the private post-dispatch counter and gesture summary without IOKit."""
from pathlib import Path
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
GPU = ROOT / 'package/gpu'
PATCH = ROOT / 'patches/drivers/Adreno740/nx769j-zzzzzzzzzzzzzz-ios27-method-time.patch'

HOST = r'''
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#include <thread>
#include "Nx769jGpuAccess.h"

enum { LockWaited, LockHeld, LockSince, LockPauses, LockExtended, LockClockWords };
struct NativeAdrenoAbiSubmit { uint8_t bytes[3104]; };
static uint64_t now;
static uint64_t tid=7, cpu, touch, readDelay;
static unsigned runtimeReads, wallReads;
static int pid=61;
static unsigned gesture;
static bool busy, inside;
static uint64_t mach_absolute_time() { ++wallReads; return now; }
static uint32_t microseconds(uint64_t from,uint64_t to) {
    return to>from ? uint32_t((to-from)/1000) : 0;
}
static void absolutetime_to_nanoseconds(uint64_t ticks,uint64_t *ns) { *ns=ticks; }
static int proc_selfpid() { return pid; }
static uint64_t current_thread() { return tid; }
static uint64_t thread_tid(uint64_t t) { return t; }
extern "C" uint64_t thread_get_runtime_self() { ++runtimeReads; now+=readDelay; return cpu; }
#if NX769J_GPU_RUNNABLE
#include "Nx769jGpuRunnable.h"
static Nx769jRunnable sample{UINT64_MAX,0,0,0};
static Nx769jRunnable endSample{UINT64_MAX,0,0,0};
static unsigned readyReads;
extern "C" uint64_t nx769j_gpu_runtime_self(Nx769jRunnable *out) {
    ++readyReads;
    *out=tid==19 ? endSample : sample;
    return thread_get_runtime_self();
}
#endif
extern "C" uint64_t nx769j_last_touch_abs() { return touch; }
extern "C" int32_t nx769j_presenter_pid() { return 61; }
#ifdef NX769J_PRESENTER_TASK
static bool sameTask=true,closed;
extern "C" bool nx769j_is_current_presenter() { return sameTask && pid==61; }
extern "C" bool nx769j_producer_closed() { return closed; }
static unsigned nx769j_bo_walk_mode() { return 1; }
struct NativeAdrenoBoTrace {
    uint64_t entered;
    uint32_t kib,flags,limit_us,create_us,wire_us,clean_us,lock_us,dispatch_us,discard_us,spans,status;
};
#endif
extern "C" uint32_t nx769j_ui_trace_active() { return gesture; }
extern "C" bool nx769j_touch_busy() { return busy; }
static std::vector<std::string> rows;
template<class... Args> void capture(const char *fmt,Args... args) {
    assert(!inside);
    char row[256];
    int n=std::snprintf(row,sizeof(row),fmt,args...);
    assert(n>0 && n<160);
    rows.emplace_back(row);
}
#define printf capture
#include "Nx769jGpuMethods.inc"
#undef printf

#if NX769J_CA_MESSAGES
static uint64_t sampled;
static uint32_t sampledGesture, opens, closes;
extern "C" void nx769j_ca_open(uint64_t at, uint32_t id) {
    assert(!sampled && at && id && at==nx769j_methods::meter.active());
    sampled=at; sampledGesture=id; ++opens;
}
extern "C" void nx769j_ca_close(uint64_t at, uint32_t id, uint64_t stop) {
    assert(at && at==sampled && at<=stop && id==sampledGesture);
    sampled=0; sampledGesture=0; ++closes;
}
static void ipcWindows() {
    now=1000000; gesture=0; busy=true;
    nx769j_gpu_methods_tick(false);
    assert(!opens && !closes);
    ++now; gesture=401;
    nx769j_gpu_methods_tick(false);
    nx769j_gpu_methods_tick(false);
    assert(opens==1 && !closes && sampledGesture==401);
    ++now; gesture=402;
    nx769j_gpu_methods_tick(false);
    assert(opens==2 && closes==1 && sampledGesture==402);
    ++now; gesture=0;
    nx769j_gpu_methods_tick(true);
    nx769j_gpu_methods_tick(true);
    assert(opens==2 && closes==2 && !sampled);
    busy=false;
    rows.clear();
}
#endif

#if NX769J_GPU_JOB_PHASES
#include "Nx769jProducerStats.h"
static uint64_t snapshotJob, snapshotTime;
extern "C" bool nx769j_producer_snapshot(uint64_t *at,uint64_t *j,uint64_t *cp) {
    *j=snapshotJob; *at=snapshotTime; *cp=10000;
    return snapshotJob && !closed;
}
static void phaseWindow() {
    using namespace nx769j_methods;
    nx769j_gpu::ProducerStats stats{};
    rows.clear();
    now=2000000000; gesture=371008; busy=true; closed=false;
    nx769j_gpu_methods_tick(false);
    const auto token=meter.active();
    snapshotJob=103; snapshotTime=now+9000;
    inside=true;
    stats.add(true,2000001,2000004,2000008,2000009,31,22,22,3000,3111);
    // Expired CP slot, stale or rejected snapshot and invalid phase order.
    stats.add(true,2000001,2000004,2000008,2000009,31,22,86,3000,3111);
    snapshotTime=token-1;
    nx769j_gpu_job_phase(20,30,45,15);
    snapshotTime=now+10000;
    nx769j_gpu_job_phase(20,19,45,15);
    nx769j_gpu_job_phase(20,30,45,10001);
    closed=true;
    nx769j_gpu_job_phase(20,30,45,15);
    inside=false;
    now+=100000;
    gesture++;
    nx769j_gpu_methods_tick(false);
    assert(rows.back()=="NX769J GJOB id=371008 j=103 t=2000001/2000004/2000008/2000009 cp=111\n");
    meter.phase(token,gesture,{105,now,2,3,4,55});
    meter.phase(meter.active(),gesture-1,{105,now,2,3,4,55});
    for (unsigned i=0;i<97;++i)
        meter.phase(meter.active(),gesture,{106+i,now,2000091,2000092,2000093,12});
    now+=100000;
    nx769j_gpu_methods_tick(true);
    assert(rows.back()=="NX769J GJOB overflow id=371009 n=1\n");
    assert(std::count_if(rows.begin(),rows.end(),[](const auto &s) {
        return s.find("NX769J GJOB id=371009 ")==0;
    })==96);
    Summary out{};
    assert(!meter.poll(++now,true,1,false,out));
    assert(meter.poll(++now,false,0,false,out) && !out.phases->count && !out.phases->overflow);
}
#endif

static void dispatch(unsigned method,unsigned elapsed,bool failed=false,unsigned flags=0) {
    uint8_t storage[nx769j_access::PacketBytes+1]={};
    auto *wire=storage+1;
    std::memcpy(wire+sizeof(NativeAdrenoAbiSubmit),&flags,sizeof(flags));
    const uint64_t locks[LockClockWords]={2000,3000,0,method==6?82u:0u,method==6?57u:0u};
    inside=true;
    const auto entered=now;
    now+=uint64_t(elapsed)*1000;
    nx769j_methods::completed(method,wire,nx769j_access::PacketBytes,entered,locks,failed);
    inside=false;
}

static void reporting() {
    now=1000000000;
    dispatch(19,1000);
    nx769j_gpu_methods_tick(false);
    assert(rows.empty());
    gesture=320008; busy=true;
    nx769j_gpu_methods_tick(false);
    dispatch(19,150);
    dispatch(5,2100);
    dispatch(19,300,false,nx769j_access::Owned|3u);
    dispatch(6,4500);
    for (unsigned method:{3u,13u,14u,16u}) dispatch(method,70);
    dispatch(2,190); dispatch(4,15,true);
    dispatch(0x7002,500000);
    dispatch(8,99);
    pid=35;
    dispatch(19,2000);
    dispatch(16,1450);
    nx769j_gpu_methods_tick(false);
    assert(rows.empty());
    busy=false;
    nx769j_gpu_methods_tick(false);
    nx769j_gpu_methods_tick(false);
#ifdef NX769J_GPU_POLL_BACKOFF
    assert(rows.size()==3 && rows.back()=="NX769J GW id=320008 waits=1 polls=82 extended=57\n");
    rows.pop_back();
#endif
    assert(rows.size()==2);
    assert(rows[0].find("id=320008 p=0 us=1001000 ms=511 s=1/2000/2000 g=0/0 w=0/0 m=1/1450/1450 ")!=std::string::npos);
    assert(rows[0].find("l=4/6 x=19/2000/")!=std::string::npos);
    assert(rows[1].find("id=320008 p=1 us=1001000 ms=511 s=2/2250/2100 g=1/300 w=1/4500 m=4/280/70 ")!=std::string::npos);
    assert(rows[1].find("b=2/205 l=20/30 x=6/4500/7 slow=2 e=1 d=0")!=std::string::npos);
    // Physical events have no scripted ID. Stop flushes once.
    busy=true; gesture=0; pid=61;
    nx769j_gpu_methods_tick(false);
    dispatch(19,100);
    nx769j_gpu_methods_tick(true);
    dispatch(5,200);
    nx769j_gpu_methods_tick(true);
    assert(rows.size()==3 && rows.back().find("id=0 p=1 ")!=std::string::npos);
}

static void rollover() {
    using namespace nx769j_methods;
    Meter m{};
    Summary out{};
    assert(!m.poll(100,true,41,false,out));
    const auto old=m.active();
    assert(!m.poll(110,true,0,false,out)); // a cancelled trace still has a touch tail
    m.note(old,true,19,false,99,111,0,0,false,false);
    m.note(old,true,19,false,115,111,0,0,false,false);
    m.note(old,true,19,false,111,115,1,1,false,false);
    assert(m.poll(120,true,42,false,out) && out.gesture==41 && out.owner[1].calls[Submit]==1);
    m.note(old,true,19,false,120,129,0,0,false,false);
    m.note(m.active(),true,6,false,121,129,0,0,false,false);
    assert(m.poll(140,false,0,false,out));
    assert(out.gesture==42 && !out.owner[1].calls[Submit] && out.owner[1].calls[Wait]==1);
}

static void gap() {
    rows.clear();
    now=2000000000; cpu=500000; tid=8; busy=true; gesture=328008; pid=61;
    nx769j_gpu_methods_tick(false);
    nx769j_swap_edge(false,303,0);
    dispatch(16,600);
    dispatch(6,1900);
    nx769j_swap_probe(303,true);
    nx769j_swap_probe(303,false);
    nx769j_swap_probe(300,true);
    tid=9; dispatch(6,2300); // concurrent presenter worker
    tid=8; pid=35; dispatch(6,1900); pid=61;
    now=2064534000; touch=now-100000; cpu+=3500000;
    nx769j_swap_edge(true,304,now);
    assert(rows.empty());
    // A discontinuous ID or a preview tail must not replace the contact sample.
    nx769j_swap_edge(false,304,0);
    now+=100000000; touch=now;
    nx769j_swap_edge(true,306,now);
    nx769j_swap_edge(false,306,0);
    now+=100000000;
    nx769j_swap_edge(true,307,now);
    busy=false;
    nx769j_gpu_methods_tick(false);
    const std::string want="NX769J GAP id=328008 swap=304 gap_us=64534 cpu_us=3500 calls=2 "
                           "wait_us=1900 obj_us=600 submit_us=0 probe=1/2 drop=0\n";
    assert(std::count(rows.begin(),rows.end(),want)==1);
    // A caller change invalidates all same-thread deltas.
    rows.clear(); busy=true; gesture=328009;
    nx769j_gpu_methods_tick(false);
    nx769j_swap_edge(false,UINT32_MAX,0);
    now+=40000000; touch=now; tid=12;
    nx769j_swap_edge(true,0,now);
    busy=false;
    nx769j_gpu_methods_tick(false);
    assert(rows.back().find("NX769J GAP id=328009 swap=0 gap_us=40000 cpu_us=-1 ")==0);
    assert(rows[rows.size()-2].find(" n=0/0/1/0/0/0 t=0/0/0 x=0/40000/2/0/0 drop=0\n")!=std::string::npos);
}

static void cpuBounds() {
    using namespace nx769j_methods;
    EdgeTimes g{},s{};
    const Edge a{100,8,1000,3,1};
    for (Edge b:{Edge{200,8,1050,4,2},Edge{200,8,1104,4,2},Edge{200,7,1050,4,2},
                 Edge{200,0,1050,4,2},Edge{200,8,999,4,2},Edge{200,8,1108,4,2}}) {
        g.add(a,b,Pair::EndBegin);
        s.add(a,b,Pair::BeginEnd);
    }
    for (auto n:g.counts) assert(n==1);
    assert(g.wall==200 && g.low==140 && g.high==150);
    assert(g.peak.result==CpuValid && g.peak.low==43 && g.peak.high==50);
    assert(!s.counts[CpuSkew] && s.counts[CpuExcess]==2);
    assert(s.wall==100 && s.low==50 && s.high==57);
    g.add(a,{210,8,1001,4,3},Pair::EndBegin);
    assert(g.peak.low==0 && g.peak.high==1);
    g.add(a,{220,8,1001,UINT64_MAX,4},Pair::EndBegin);
    assert(g.peak.result==CpuExcess && g.peak.high==0);
    g.add(a,{99,8,1001,4,5},Pair::EndBegin);
    assert(g.peak.swap==4);

    for (auto pair:{Pair::BeginBegin,Pair::EndEnd}) {
        EdgeTimes r{};
        const unsigned outside=pair==Pair::BeginBegin ? 11 : 3;
        r.add(a,{200,8,1050,11,2},pair,true);
        assert(r.peak.low==50-outside && r.peak.high==50+14-outside);
        r.add(a,{200,8,1100+outside,11,2},pair,true);
        assert(r.peak.result==CpuSkew && r.peak.low==100 && r.peak.high==100);
        r.add(a,{200,8,1101+outside,11,2},pair,true);
        r.add(a,{200,9,1050,11,2},pair,true);
        r.add(a,{200,0,1050,11,2},pair,true);
        r.add(a,{200,8,999,11,2},pair,true);
        for (auto n:r.counts) assert(n==1);
        assert(r.wall==200 && r.low==150-outside && r.high==164-outside);
    }
}

static void roleWindow() {
    rows.clear(); busy=true; gesture=369008; pid=61; now=5000000000;
    nx769j_gpu_methods_tick(false);
    runtimeReads=wallReads=0;
#if NX769J_GPU_RUNNABLE
    readyReads=0;
    sample={1000000000,0,101,17};
    endSample={500000000,0,25,2};
#endif
    auto frame=[](unsigned swap, unsigned begin, unsigned end, unsigned first, unsigned last) {
        now=touch=5000000000+begin*1000000; tid=17; cpu=first*1000000;
        nx769j_swap_edge(true,swap,now);
        now=5000000000+end*1000000; tid=19; cpu=last*1000000;
        nx769j_swap_edge(false,swap,0);
    };
    frame(601,0,10,100,50);
#if NX769J_GPU_RUNNABLE
    sample={1032000000,5032000000,102,18};
    endSample={529000000,5046000000,29,3};
#endif
    frame(602,40,50,106,60);
    frame(603,60,100,111,65);
    frame(604,105,110,113,66);
    assert(runtimeReads==8 && wallReads==12 && rows.empty());
    busy=false;
    nx769j_gpu_methods_tick(false);
    // Neither role's longest full cycle contains the largest gap.
#if NX769J_GPU_RUNNABLE
    assert(rows[5]=="NX769J GREADY id=369008 v=1 us=5000000 swap=602 b=32000/32000 "
                    "q=2000/2000 sw=1/1 wake=1/8000\n");
#if NX769J_GPU_JOB_PHASES
    assert(readyReads==8 && rows.size()==8);
    assert(rows[6]=="NX769J GEND id=369008 v=1 us=5000000 swap=602 b=29000/29000 "
                    "q=1000/1000 sw=4/1 wake=1/4000\n");
#else
    assert(readyReads==4 && rows.size()==7);
#endif
    endSample=sample={UINT64_MAX,0,0,0};
#else
    assert(rows.size()==6);
#endif
    assert(rows[3]=="NX769J GROLE id=369008 v=1 p=0 us=5000000 n=3/0/0/0/0/0 "
                    "t=105000/13000/13000 x=602/40000/0/6000/6000 g=30000 drop=0\n");
    assert(rows[4]=="NX769J GROLE id=369008 v=1 p=1 us=5000000 n=3/0/0/0/0/0 "
                    "t=100000/16000/16000 x=602/40000/0/10000/10000 g=30000 drop=0\n");
    assert(rows.back().find("NX769J GAP id=369008 swap=602 gap_us=30000 cpu_us=-1 ")==0);
}

#if NX769J_GPU_RUNNABLE
static void readyBounds() {
    using namespace nx769j_methods;
    RoleRun r{{100,0,7,3},{160,970,8,4},30,3,7,1000};
    RoleRun::Bounds b{};
    assert(r.split(100,b) && b.blockedLow==53 && b.blockedHigh==63 &&
           b.queuedLow==7 && b.queuedHigh==17 && b.afterWake==30);
    r.last={100,0,9,4}; // Runnable switch-outs, including preemption.
    assert(r.split(100,b) && b.blockedLow==0 && b.blockedHigh==3 &&
           b.queuedLow==67 && b.queuedHigh==77 && b.afterWake==UINT64_MAX);
    r.last={160,0,10,5}; // Earlier sleep followed by preemption loses the wake.
    assert(r.split(100,b) && b.blockedLow==53 && b.afterWake==UINT64_MAX);
    r.last={160,1001,8,4}; // The wake occurred inside the last sampling bracket.
    assert(r.split(100,b) && b.afterWake==UINT64_MAX);
    r.cpu=47;
    assert(r.split(100,b) && b.queuedLow==0 && b.queuedHigh==0);
    r.cpu=48;
    assert(!r.split(100,b));
    r.cpu=UINT64_MAX;
    assert(!r.split(100,b));
    r.cpu=30;
    for (Nx769jRunnable s: {Nx769jRunnable{99,0,8,4}, {UINT64_MAX,0,8,4},
             {100,0,6,3},{100,0,8,2},{100,0,8,5},{160,0,7,3},{100,0,7,3}}) {
        r.last=s;
        assert(!r.split(100,b));
    }
    r.cpu=100;
    assert(r.split(100,b) && !b.switches && !b.migrations);
    r.first.blockedBase=UINT64_MAX;
    assert(!r.split(100,b));

    // Enumerate every assignment to blocked / queued / running at each edge.
    for (unsigned c=0;c<=24;++c) for (unsigned d=0;d<=24-c;++d)
    for (unsigned x=0;x<=2;++x) for (unsigned y=0;y<=2-x;++y)
    for (unsigned u=0;u<=3;++u) for (unsigned v=0;v<=3-u;++v) {
        // 24 ticks in the overlap. The first 2 ticks are inside the wall
        // interval, and the final 3 are exclusively inside the sample.
        RoleRun a{{100,0,3,0},{100+d+v,0,8,0},c+u,2,3,1000};
        assert(a.split(26,b));
        unsigned block=d+y, queue=26-(c+x)-block;
        assert(b.blockedLow<=block && block<=b.blockedHigh &&
               b.queuedLow<=queue && queue<=b.queuedHigh);
    }
}

#if NX769J_GPU_JOB_PHASES
static void endBrackets() {
    using namespace nx769j_methods;
    for (unsigned mode=0;mode<6;++mode) {
        Meter m{};
        Summary s{};
        assert(!m.poll(100,true,1,false,s));
        const Nx769jRunnable first{20,0,5,1}, last{80,213,7,2};
        m.edge(100,1,true,7,110,7,1,true,1);
        m.edge(100,1,false,7,130,9,30,false,3,mode==1 ? nullptr : &first);
        m.edge(100,1,true,8,200,7,2,true,1);
        // Mode 5 exceeds the earlier End bracket by one tick. Using
        // the later bracket to permit CPU + blocked overrun would pass it.
        m.edge(100,1,false,8,230,mode==2 ? 10 : 9,mode==5 ? 74 : 60,false,11,
               mode==3 ? nullptr : &last);
        if (mode==4) {
            m.edge(100,1,true,9,320,7,3,true,1);
            m.edge(100,1,false,9,340,9,65,false,3,nullptr);
        }
        assert(m.poll(350,false,0,false,s));
        RoleRun::Bounds b{};
        const auto &p=s.role[1].peak;
        const bool valid=p.result<=CpuSkew && s.endRun.split(p.wall,b);
        assert(valid==(mode==0));
        if (valid) assert(p.swap==8 && p.low==27 && p.high==41 &&
                          b.blockedLow==57 && b.blockedHigh==71 && b.queuedLow==0 &&
                          b.queuedHigh==13 && b.afterWake==17 && b.switches==2 && b.migrations==1);
    }
}
#endif
#endif

static void roleDiscontinuities() {
    using namespace nx769j_methods;
    Meter m{};
    Summary out{};
    assert(!m.poll(100,true,1,false,out));
    auto begin=[&](unsigned id,unsigned at,bool recent=true) {
        m.edge(m.active(),1,true,id,at,7,at/2,recent,1);
    };
    auto end=[&](unsigned id,unsigned at) {
        m.edge(m.active(),1,false,id,at,9,at/3,false,1);
    };
    begin(1,101); end(1,110);
    begin(3,120); end(3,130); // skipped ID
    begin(4,140,false); end(4,150);
    begin(5,160); end(5,170);
    begin(6,180); begin(7,190); end(7,200);
    begin(8,200); end(8,210); // no positive gap
    begin(9,220); end(10,230);
    begin(11,240); end(11,250);
    begin(12,260); end(12,255);
    begin(13,270); end(13,280);
    assert(m.poll(290,true,2,false,out) && !out.roleGap);
    m.edge(290,2,true,14,300,7,150,true,1);
    m.edge(290,2,false,14,310,9,100,false,1);
    m.edge(290,2,true,UINT32_MAX,320,7,160,true,1);
    m.edge(290,2,false,UINT32_MAX,330,9,110,false,1);
    m.edge(290,2,true,0,340,8,170,true,1);
    m.edge(290,2,false,0,350,9,115,false,1);
    assert(m.poll(360,false,0,false,out) && out.roleGap==10);
    assert(out.role[0].peak.result==CpuChanged && !out.role[0].wall);
    assert(out.role[1].peak.swap==0 && out.role[1].wall==20 && out.role[1].low==4 &&
           out.role[1].high==6);
}

static void cpuWindow() {
    rows.clear(); busy=true; gesture=328010; pid=61; tid=11;
    now=4000000000; cpu=5000000; readDelay=4000;
    nx769j_gpu_methods_tick(false);
    runtimeReads=wallReads=0;
    nx769j_swap_edge(false,500,0);
    const auto begin=now+20000000;
    now=begin+6000; touch=begin; cpu+=20008000;
    nx769j_swap_edge(true,501,begin);
    now=begin+9996000; cpu+=3000000;
    nx769j_swap_edge(false,501,0);
    assert(runtimeReads==3 && wallReads==5 && rows.empty());
    busy=false;
    nx769j_gpu_methods_tick(false);
    assert(rows.size()==4);
    assert(rows[1]=="NX769J GCPU id=328010 v=1 p=0 us=4000000 n=0/1/0/0/0/0 "
                    "t=20000/19994/20000 x=501/20000/1/19994/20000 drop=0\n");
    assert(rows[2]=="NX769J GCPU id=328010 v=1 p=1 us=4000000 n=1/0/0/0/0/0 "
                    "t=10000/3000/3014 x=501/10000/0/3000/3014 drop=0\n");
    assert(rows[3].find("NX769J GAP id=328010 swap=501 gap_us=20000 cpu_us=-1 ")==0);
    readDelay=0;

    // A missing End, a mismatched ID or a stale window cannot donate a sample.
    using namespace nx769j_methods;
    Meter m{};
    Summary out{};
    assert(!m.poll(100,true,1,false,out));
    m.edge(100,1,true,1,110,1,20,true,2);
    m.edge(100,1,false,2,120,1,24,false,2);
    m.edge(100,1,true,3,135,1,29,false,2);
    m.edge(100,1,true,4,145,1,30,true,2);
    assert(m.poll(150,true,2,false,out));
    assert(!out.cpu[0].peak.wall && !out.cpu[1].peak.wall);
    m.edge(100,1,false,4,155,1,32,false,2);
    m.edge(150,2,false,4,155,1,32,false,2);
    assert(m.poll(170,false,0,false,out));
    assert(!out.cpu[0].peak.wall && !out.cpu[1].peak.wall);
}

static void concurrent() {
    using namespace nx769j_methods;
    Meter m{};
    Summary out{};
    assert(!m.poll(10,true,100,false,out));
    const auto token=m.active();
    std::thread writers[4];
    for (unsigned j=0;j<4;++j) writers[j]=std::thread([&,j] {
        for (unsigned i=0;i<10000;++i) m.note(token,j&1,19,false,11,19,2,4,false,true);
    });
    for (auto &thread:writers) thread.join();
    assert(m.poll(50,false,0,false,out));
    unsigned total=out.dropped;
    for (const auto &v:out.owner) {
        const unsigned n=v.calls[Submit];
        assert(v.elapsed[Submit]==8u*n && v.waited==2u*n && v.held==4u*n && v.slow==n);
        total+=n;
    }
    assert(total==40000);
}
#ifdef NX769J_PRESENTER_TASK
static void identity() {
    using namespace nx769j_methods;
    now=3000000000; pid=61; gesture=350001; tid=13;
    Summary s{};
    assert(!meter.poll(now,true,gesture,false,s) && boActive());
    nx769j_swap_edge(false,77,0);
    for (unsigned i=0; i<3; ++i) {
        sameTask=i!=0;
        closed=i==1;
        NativeAdrenoBoTrace bo{};
        bo.entered=now; bo.kib=83968;
        boTrace(bo,now+(3-i)*1000000,20992,32);
        dispatch(19,100);
        nx769j_swap_probe(77,true);
        touch=now;
        nx769j_swap_edge(true,78,now);
    }
    assert(meter.poll(now,false,0,false,s));
    assert(s.measured==1 && s.adopted==1 && s.allocation.us==1000);
    assert(s.owner[1].calls[Submit]==1 && s.owner[0].calls[Submit]==2);
    assert(s.peak.elapsed==300000 && s.peak.calls==1 && s.peak.probes==1 && s.peak.busy==1);
}
#endif
int main() {
#if NX769J_CA_MESSAGES
    ipcWindows();
#endif
    reporting(); rollover(); gap(); concurrent(); cpuBounds(); cpuWindow();
    roleWindow(); roleDiscontinuities();
#if NX769J_GPU_RUNNABLE
    readyBounds();
#if NX769J_GPU_JOB_PHASES
    endBrackets();
#endif
#endif
#ifdef NX769J_PRESENTER_TASK
    identity();
#endif
#if NX769J_GPU_JOB_PHASES
    phaseWindow();
#endif
}
'''


class GpuMethods(unittest.TestCase):
    def test_scoped_after_dispatch(self):
        patch = PATCH.read_text(encoding='utf-8')
        self.assertEqual(patch.count('--- a/'), 1)
        self.assertIn('--- a/NativeAdrenoPublish.cpp', patch)
        self.assertIn(PATCH.name, (ROOT/'scripts/build-nx769j-gpu.py').read_text(encoding='utf-8'))
        self.assertLess(patch.index('status=runTimed('), patch.index('nx769j_methods::completed('))
        self.assertEqual(patch.count('+#if defined(NX769J_RESIDENT_IO) && NX769J_RESIDENT_IO'), 2)
        power = (GPU/'GpuPower.cpp').read_text(encoding='utf-8')
        worker = power[power.index('void residentVotes('):power.index('void worker(')]
        self.assertLess(worker.index('__atomic_store_n(&gPerformanceOwner,0u'), worker.index('nx769j_gpu_methods_tick(false)'))
        self.assertIn('nx769j_gpu_methods_tick(true)', worker)

    def test_windows_and_competing_clients(self):
        cc = os.environ.get('CXX') or shutil.which('g++') or shutil.which('clang++')
        if not cc:
            self.skipTest('host C++ compiler required')
        with tempfile.TemporaryDirectory() as tmp:
            src, exe = Path(tmp)/'methods.cpp', Path(tmp)/'methods.exe'
            src.write_text(HOST, encoding='utf-8')
            task = ['-DNX769J_RESIDENT_IO=1', '-DNX769J_PRESENTER_TASK=1', '-DNX769J_BO_PHASES=1']
            for options in ([], ['-DNX769J_GPU_POLL_BACKOFF=1'], task, task+['-DNX769J_GPU_RUNNABLE=1'],
                            task+['-DNX769J_GPU_RUNNABLE=1','-DNX769J_GPU_JOB_PHASES=1'],
                            task+['-DNX769J_GPU_RUNNABLE=1','-DNX769J_GPU_JOB_PHASES=1','-DNX769J_CA_MESSAGES=1']):
                subprocess.run([cc, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2', '-pthread',
                                *options, *shlex.split(os.environ.get('CXXFLAGS', '')), '-UNDEBUG',
                                '-I', GPU, src, '-o', exe], check=True, timeout=45)
                subprocess.run([exe], check=True, timeout=12)


if __name__ == '__main__':
    unittest.main()
