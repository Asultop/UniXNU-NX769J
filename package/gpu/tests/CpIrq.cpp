// SPDX-License-Identifier: BSD-2-Clause-Patent
// Inject events into the paired ArmCpu and publisher source files.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <initializer_list>
#define NX769J_GPU_IRQ 1
#define NX769J_CP_IRQ_HOST 1
#define NX769J_GPU_MAINLINE 1
#define NX769J_GPU_IMPORT_ALIAS 1
#define NX769J_RESIDENT_IO 1
#define NX769J_ORDERLY_EDL 1
using IOReturn=int;
enum {kIOReturnSuccess,kIOReturnNotReady,kIOReturnTimeout,kIOReturnExclusiveAccess,kIOReturnNoResources,
      kIOReturnBadArgument,kIOReturnNotFound,kIOReturnBusy,THREAD_CALL_PRIORITY_HIGH,THREAD_CALL_OPTIONS_ONCE,
      THREAD_UNINT,THREAD_TIMED_OUT,NativeAdrenoMethodWaitFence,NSEC_PER_USEC};
using thread_call_param_t=void *;
using thread_call_t=void (*)(void *,void *);
static constexpr unsigned Bit=1u<<12,Cp=1u<<20,Line=332,Word=40;
struct Context {
    bool hard=false,noAlloc=false,unmaskFail=false,maskFail=false,early=false,wrongRouter=false,
        wrongGroup=false,wrongPriority=false,badStatus=false,badWrite=false,stuck=false,badWait=false,inAcquire=false;
    unsigned arg=1,status=Cp,mask=0x33d283c2,acks=0,woken=0,reads=0,sleeps=0,polls=0,displays=0,
        dispatch=0,armed=0,burst=0,highest=0,priority=0,mark=0;
    uint64_t time=0,router=0,expiry=0;
    unsigned busy=0,delay=0,lag=0,gx=0,drop=0,gmuReads=0,unlockHints=0;
    bool clearing=false,failedGmu=false,foreign=false;
    unsigned gxAfter=0,dropAfter=0;
    unsigned reset=0,ready=1,ao=0,cm3=0,unsafe=0,when=0,cleared=0;
    bool waiting=false,refuseWait=false;
    void *eventKey=nullptr;
    uint64_t deadline=0;
    unsigned regs[1024]{};
    uint64_t mpidr=0x81000000ULL,typer=1;
    unsigned frameWake=0, frameEnable=1u|(1u<<27), lostHardMasks=0, hardMasks=0;
    bool noProof=false, activeStuck=false, noActive=false;
    unsigned ctl=0x12,rwp=0,routeWrites=0,routeReads=0,staleReads=0;
    bool firstWriteLost=false,alternate=false;
    uint64_t forceBits=0;
    thread_call_t queue=nullptr;
    void (*event)()=nullptr;
    void (*onAcquire)()=nullptr;
} host;
struct IOLock {bool held=false;} submitLock,wakeLock,regLock;
void IOLockLock(IOLock *p){
    assert(!host.hard && !p->held && !(p==&submitLock && wakeLock.held));
    p->held=true;
}
void IOLockUnlock(IOLock *p){assert(!host.hard && p->held);p->held=false;}
void IOLockWakeup(IOLock *p,void *,bool){assert(p->held && !host.hard);if (p==&wakeLock)++host.woken;}
bool IOLockTryLock(IOLock *p){if(p->held)return false;IOLockLock(p);return true;}
IOLock *spiRegistrationLock(){return &regLock;}
static constexpr unsigned ARMCPU_SPI_SLOTS=24;
struct Spi {unsigned id;void (*handler)(void*);void *context;uint64_t count,targetAffinity;};
static Spi gSpi[ARMCPU_SPI_SLOTS]{};
static unsigned gSpiUsed,gSpiRoutes[1024],gDist=1,armcpu_gic_ready=1,gSmpSpiReady=1,gSpiCpuArg=1,
    gSpiParkedToBoot,gSpiRrCursor,armcpu_spi_retargeted;
static uint64_t gBootAffinity=0x200,affinity=0x200;
static uint64_t gCoreAffinity[8]{},gFramesSize=0x20000,gRedistStride=0;
static uintptr_t gFrames=0x50000;
static unsigned gCoreSeen=0x7f,gCoreOnlineMask=0x7f,gBootLogicalId=1;
static unsigned armcpu_core_timer[8]={1},armcpu_core_sgi[8]{};
static constexpr unsigned kSgiPpiEnable=1u|(1u<<27);
static bool gSleepEnabled=false;
static uint64_t spiSelectAffinity(unsigned,void *){return affinity;}
static void callPrimary(){
    assert(gSpi[0].id==Line && gSpi[0].handler && !host.hard);
    if(!host.noActive)host.regs[(0x300+Word)/4]|=Bit;
    host.hard=true;gSpi[0].handler(nullptr);host.hard=false;
    if(!host.activeStuck)host.regs[(0x300+Word)/4]&=~Bit;
}
static bool enabled(){return (host.regs[(0x100+Word)/4]&Bit)!=0;}
static unsigned read32(unsigned base,unsigned r){
    if(base==gFrames && r==0x14)return host.frameWake;
    if(base==gFrames+0x10000 && r==0x100)return host.frameEnable;
    assert((r&3)==0 && r<4096);
    if(!r) {
        if(host.rwp){--host.rwp;return host.ctl|(1u<<31);}
        return host.ctl;
    }
    return r==4 ? 31 : host.regs[r/4];
}
static void write32(unsigned,unsigned r,unsigned v){
    assert((r&3)==0 && r<4096);
    if(r>=0x180 && r<0x200){
        if(host.hard && ++host.hardMasks<=host.lostHardMasks)return;
        if(!host.maskFail)host.regs[(r-0x80)/4]&=~v;
    } else if(r>=0x100 && r<0x180){
        if(!host.unmaskFail)host.regs[r/4]|=v;
        ++host.armed;
        if(host.armed==1 && !host.noProof && enabled() && host.status==Cp)callPrimary();
        else if(host.early){host.early=false;callPrimary();}
    } else if(!host.wrongGroup || r!=0x80+Word)host.regs[r/4]=v;
}
static void write8(unsigned,unsigned,unsigned v){host.priority=v;}
static unsigned read8(unsigned,unsigned){return host.wrongPriority ? 0 : host.priority;}
static void write64(unsigned,unsigned off,uint64_t v){
    assert(!host.hard && regLock.held && !enabled() && off==0x6a60);
    if(++host.routeWrites!=1 || !host.firstWriteLost)host.router=v;
}
static uint64_t read64(unsigned base,unsigned off){
    if(base==gFrames && off==8)return host.typer;
    assert(!host.hard && regLock.held && off==0x6a60);
    ++host.routeReads;
    if(host.routeReads<=host.staleReads || (host.alternate && (host.routeReads&1)))return 0x200;
    return host.wrongRouter ? 0x300 : host.router|host.forceBits;
}
static bool waitClear(unsigned,unsigned,unsigned){assert(!host.hard);return !host.badWait;}
static void barrier(){}
static void nxTestRouteLog(const char *,...) {}
#define printf nxTestRouteLog
#include "arm-model.inc"
#undef printf
static void dsb(unsigned v){assert(!host.hard && submitLock.held && v==15);}
#define __builtin_arm_dsb dsb
static bool PE_parse_boot_argn(const char *n,unsigned *arg,unsigned size){
    assert(!strcmp(n,"nx-irq") && size==sizeof(unsigned));*arg=host.arg;return host.arg!=0;
}
static thread_call_t thread_call_allocate_with_options(thread_call_t f,void *,unsigned p,unsigned flags){
    assert(p==THREAD_CALL_PRIORITY_HIGH && flags==THREAD_CALL_OPTIONS_ONCE && !host.hard);
    return host.noAlloc ? nullptr : f;
}
static bool thread_call_free(thread_call_t f){assert(!host.hard && f);return true;}
static bool thread_call_enter(thread_call_t f){
    assert(host.hard && f && (!enabled() || host.maskFail));
    bool old=host.queue!=nullptr;host.queue=f;++host.burst;return old;
}
static void run(){
    assert(!host.hard && host.queue);
    const auto f=host.queue;host.queue=nullptr;f(nullptr,nullptr);
}
static void IOLog(const char *,...){assert(!host.hard && !submitLock.held);}
static uint64_t now(void *){return host.time;}
static void clock_interval_to_deadline(unsigned us,unsigned unit,uint64_t *d){
    assert(unit==NSEC_PER_USEC); *d=host.time+us;
}
static void event(){if(host.event){const auto f=host.event;host.event=nullptr;f();}}
static int idle(void *){assert(!submitLock.held);++host.polls;host.time+=20;event();return 0;}
static int IOLockSleepDeadline(IOLock *p,void *,uint64_t deadline,int){
    assert(p->held && !host.hard && p==&wakeLock && deadline<=host.expiry &&
           deadline>host.time && deadline-host.time<=200);
    ++host.sleeps;unsigned count=host.woken;
    IOLockUnlock(p);event();IOLockLock(p);
    if(host.woken==count){host.time=deadline;return THREAD_TIMED_OUT;}
    return 0;
}
using event_t=void *;
enum {THREAD_WAITING=20,THREAD_AWAKENED,THREAD_CONTINUE_NULL};
static bool ml_get_interrupts_enabled(){return host.unsafe!=1;}
static bool ml_at_interrupt_context(){return host.unsafe==2;}
extern "C" int get_preemption_level(){return host.unsafe==3;}
static int current_thread(){return 1;}
static void thread_wakeup(event_t key){
    assert(!host.hard && wakeLock.held);
    if(host.eventKey==key)host.waiting=false;
    ++host.woken;
}
static int assert_wait_timeout(event_t key,int intent,unsigned us,unsigned unit){
    assert(!host.hard && !wakeLock.held && !submitLock.held && intent==THREAD_UNINT);
    assert(!host.waiting && !host.eventKey && us && us<=200 && unit==NSEC_PER_USEC);
    assert(host.time+us<=host.expiry);
    if(host.refuseWait)return THREAD_TIMED_OUT;
    if(host.when==1)event();
    host.waiting=true;host.eventKey=key;host.deadline=host.time+us;
    if(host.when==2)event();
    return THREAD_WAITING;
}
static int clear_wait(int thread,int why){
    assert(thread==1 && why==THREAD_AWAKENED && !wakeLock.held && !submitLock.held && host.eventKey);
    host.waiting=false;host.eventKey=nullptr;++host.cleared;
    return 0;
}
static int thread_block(int continuation){
    assert(!host.hard && !wakeLock.held && !submitLock.held && host.eventKey);
    assert(continuation==THREAD_CONTINUE_NULL);
    ++host.sleeps;event();
    bool expired=host.waiting;
    host.waiting=false;host.eventKey=nullptr;
    if(expired)host.time=host.deadline;
    return expired ? int(THREAD_TIMED_OUT) : int(THREAD_AWAKENED);
}
static void IOSleep(unsigned n){host.time+=1000*n;event();}
static uint64_t mach_absolute_time(){return host.time;}
static void absolutetime_to_nanoseconds(uint64_t ticks,uint64_t *ns){*ns=ticks*1000;}
extern "C" int nx769j_driver_resetting(){return 1;}
extern "C" bool nx769j_gpu_admission_closed(void);
static void IODelay(unsigned us){
    assert(!host.hard && submitLock.held && us==1);
    ++host.delay;
}
namespace nx769j_gpu {
int gmuRead(unsigned r,unsigned *v){
    assert(!host.hard && submitLock.held);
    ++host.gmuReads;
    if(r==0x1f800)*v=host.reset;
    else if(r==0x1f980)*v=host.ready;
    else if(r==0x23b05)*v=host.ao;
    else if(r==0x1f992)*v=host.cm3;
    else if (r==0x23b10) {
        *v=host.busy ? 1 : 0;
        if(host.busy)--host.busy;
    } else if(r==0x1f8d0)*v=host.gx;
    else {assert(r==0x23b13);*v=host.drop;}
    return host.failedGmu;
}
int gpuRead32(void *,uint32_t r,uint32_t *v){
    assert(!host.hard && submitLock.held && (r==0x38 || r==0x201));
    if(r==0x201 && host.clearing) {
        if(host.lag)--host.lag;
        else {host.clearing=false;host.status=0;}
        if(host.foreign)host.status|=2;
    }
    ++host.reads;*v=r==0x38 ? host.mask : host.status;return host.badStatus;
}
int gpuWrite32(void *,uint32_t r,uint32_t v){
    assert(r==0x37 && v==Cp && host.status==Cp && submitLock.held && !host.hard && !enabled());
    assert(gNxGpuExclusive && !nx769j_gpu_admission_closed());
    ++host.acks;
    if(!host.badWrite && !host.stuck)host.clearing=true;
    host.gx=host.gxAfter;host.drop=host.dropAfter;
    return host.badWrite;
}
}
struct Clock {void *cookie=nullptr;uint64_t (*now_us)(void *)=now;int (*idle)(void*)=::idle;};
struct FenceWaiter {uint32_t fence;bool armed;FenceWaiter *next,*prev;uint32_t nxGeneration=0;};
struct Ring {
    unsigned issued=2,done=2;
    bool bad=false,failed=false;
    unsigned lastSubmitted()const{return issued;}
    bool poisoned()const{return bad;}
    int fenceValue(uint32_t *value)const{*value=done;return failed;}
    int idle(Clock *,unsigned){return done==issued ? kIOReturnSuccess : kIOReturnTimeout;}
} ring;
struct Vm {bool bad=false;bool poisoned()const{return bad;}} vm;
struct Info {unsigned chip_id=0x43051401;} info;
struct NativeAdrenoPreemptStats {unsigned triggers=0,completed=0;};
struct NativeAdrenoSubmit {
    unsigned epoch=1,prefix=2;
    bool dead=false,two=false,retiring=false;
    bool nxSingleRing(Ring *r)const{return !two && r==&ring;}
    bool preemption()const{return two;}
    bool poisoned()const{return dead;}
    bool hasAnyRetiring()const{return retiring;}
    bool outstanding()const{return prefix<ring.issued;}
    bool hasRetiringFenceAtOrBefore(unsigned)const{return retiring;}
    bool fencePending(unsigned n)const{return retiring || (n>ring.done && n<=ring.issued);}
    Vm *defaultVm()const{return &vm;}
    unsigned recoveryEpoch()const{return epoch;}
    bool softwareFenceStatus(unsigned *i,unsigned *p,unsigned *r)const{
        *i=ring.issued;*p=prefix;r[0]=r[1]=prefix;return true;
    }
    int retireCompleted(){assert(!retiring);prefix=ring.done;return 0;}
    bool fenceProgress(unsigned *i,unsigned *p,unsigned *r){
        *i=ring.issued;*p=prefix;r[0]=ring.done;r[1]=0;return true;
    }
    void checkDisplayWatchLockFree(){assert(!host.hard);}
    void setDeferSubmitAcquire(bool b){assert(!b);}
    NativeAdrenoPreemptStats preemptStats(){return {};}
    struct RetireBatch {
        unsigned acquire_count=0,inline_retired=0,upto=0;
        bool acquired=false,more=false;
        void nxRunAcquires(){
            assert(!host.hard && !submitLock.held);
            host.inAcquire=true;if(host.onAcquire)host.onAcquire();
            acquired=true;host.inAcquire=false;
        }
    };
    int beginRetireCompleted(RetireBatch *b){
        if(prefix<ring.done){b->upto=ring.done;b->acquire_count=1;retiring=true;}
        return 0;
    }
    int finishRetireCompleted(RetireBatch &b){
        assert(retiring && b.acquired && submitLock.held);
        prefix=b.upto;retiring=false;return 0;
    }
} submit;
struct Published {
    bool published=true,wake_by_interrupt=true,interrupts=false,retire_in_flight=false;
    Info *info=&::info;Vm *vm=&::vm;Ring *ring=&::ring;NativeAdrenoSubmit *submit=&::submit;
    IOLock *lock=&submitLock,*wake_lock=&wakeLock;
    bool fence_call=true;Clock clock{};FenceWaiter *waiters=nullptr;
} g;
static uint64_t native_adreno_retire_unlocked[4],native_adreno_fence_wake[8],native_adreno_wait_outer[5];
static void waitRetireIdleLocked(){assert(!g.retire_in_flight);}
static bool waitRetireIdleLockedDeadline(uint64_t t){host.time=t;return false;}
static void publishSharedStatus(){
    assert(submitLock.held && !host.inAcquire && submit.prefix<=ring.done);
    host.highest=submit.prefix;
}
#include "pass-model.inc"
static void nx769j_display_progress(uint32_t);
#include "Nx769jCpIrq.inc"
#include "Nx769jGpuDrain.inc"

struct NativeAdrenoAbiWaitFence {uint64_t fence,timeout_ns;};
static bool fencePending(uint64_t f){
    const bool pending=f && f<=UINT32_MAX && submit.fencePending(uint32_t(f));
    if(host.mark==1){host.mark=0;event();}
    return pending;
}
static void lockTimed(uint64_t *){IOLockLock(g.lock);}
static void unlockTimed(uint64_t *){IOLockUnlock(g.lock);}
static void nx769j_display_progress(uint32_t f){
    assert(!submitLock.held && !host.hard && f<=submit.prefix);
    if(f)++host.displays;
    else {assert(!g.retire_in_flight);++host.unlockHints;}
}
static void nx769j_note_wait_result(IOReturn,uint64_t,uint64_t){}
struct Client {
    bool live_=true;
    Client *core_=this;
    int dispatch(unsigned,NativeAdrenoAbiWaitFence *p,size_t,void *,size_t,Clock *){
        assert(p->timeout_ns==0 && submitLock.held);
        ++host.dispatch;
        if(!p->fence || p->fence>ring.issued)return kIOReturnBadArgument;
        if(p->fence>ring.done)return kIOReturnTimeout;
        return submit.retireCompleted();
    }
};
static IOReturn wait(Client *connection,uint64_t f,uint64_t us){
    unsigned method=NativeAdrenoMethodWaitFence;
    NativeAdrenoAbiWaitFence req{f,us*1000};
    size_t input_size=sizeof(req),output_size=0;
    void *input=&req,*output=nullptr;
    uint64_t lockWait[4]={};IOReturn status=kIOReturnNotReady;
    host.expiry=host.time+us;
#include "wait-model.inc"
    assert(!wakeLock.held && !submitLock.held && !g.waiters && !g.interrupts);
    return status;
}
static void reset(){
    assert(!wakeLock.held && !submitLock.held && !regLock.held);
    gCoreOnlineMask=gCoreSeen=0x7f;gCoreAffinity[0]=0;armcpu_core_timer[0]=1;
    gSleepEnabled=false;gSpiParkedToBoot=0;
    host=Context{};host.router=0x200;nxGpuClosing=0;g=Published{};ring=Ring{};submit=NativeAdrenoSubmit{};info=Info{};vm=Vm{};
    armcpu_gic_ready=1;gDist=1;gSpiUsed=0;affinity=0x200;gNxGpuExclusive=0;
    for(auto &v:gSpiRoutes)v=0;
    for(auto &v:gSpi)v={};
    nx_irq::work=nullptr;nx_irq::owned=false;nx_irq::tb710::totals={};
    nx_irq::phase=nx_irq::completed=nx_irq::slices=nx_irq::fallbacks=nx_irq::failure=nx_irq::early=0;
}
static void install(){
    reset();nx_irq::install();
    assert(gSpiUsed==1 && nx_irq::owned && nx_irq::state()==nx_irq::Armed && !nx_irq::active());
    assert(enabled() && host.acks==1 && host.armed==3 && !host.status);
    assert(armcpu_spi_share(Line,nx_irq::primary,nullptr)==kIOReturnExclusiveAccess);
    assert(armcpu_spi_attach(Line,false,nx_irq::primary,nullptr,nullptr,nullptr)==kIOReturnExclusiveAccess);
    assert(armcpu_spi_mask(Line,false)==kIOReturnExclusiveAccess);
}
static void raise(){
    host.status=Cp;ring.done=ring.issued;callPrimary();
}
static void qualify(){
    install();++ring.issued;raise();run();
    assert(nx_irq::active() && nx_irq::completed==1 && enabled() && host.highest==3);
}
static void stop(){
    IOLockLock(g.lock);assert(nx_irq::stopLocked(nx_irq::Recovery));IOLockUnlock(g.lock);
}
int main(){

    for(unsigned side=0;side<2;++side)for(unsigned bit=1;bit<=2;++bit)for(unsigned when=0;when<2;++when){
        qualify();
        unsigned reads=host.reads,writes=host.acks;
        if(!when)(side ? host.drop : host.gx)=bit;
        else (side ? host.dropAfter : host.gxAfter)=bit;
        ++ring.issued;raise();run();
        assert(!nx_irq::active() && !enabled() && !host.queue && submit.prefix==3);
        assert(host.acks==writes+when && host.reads==reads+2*when);
    }
    puts("PASS 8 live GX and dropped-write transitions before status and after W1C");
    for(unsigned where=0;where<2;++where)for(unsigned fault=0;fault<9;++fault){
        if(where)qualify();else reset();
        const unsigned reads=host.reads,acks=host.acks;
        switch(fault){
        case 0:host.reset=1;break;
        case 1:host.ready=0;break;
        case 2:host.ready=UINT32_MAX;break;
        case 3:host.ao=1;break;
        case 4:host.ao=8;break;
        case 5:host.ao=32;break;
        case 6:host.cm3=1u<<15;break;
        case 7:host.cm3=1u<<23;break;
        case 8:host.failedGmu=true;break;
        }
        if(where){++ring.issued;raise();run();}else nx_irq::install();
        assert(nx_irq::failure==nx_irq::HfiFault && !enabled() && !nx_irq::active());
        assert(host.reads==reads && host.acks==acks);
    }
    for(unsigned when=1;when<=2;++when)for(unsigned recovery=0;recovery<2;++recovery){
        qualify();++ring.issued;host.when=when;
        if(recovery)host.event=[](){stop();ring.done=ring.issued;};
        else host.event=[](){raise();run();};
        Client c;
        assert(wait(&c,4,1000)==kIOReturnSuccess);
        assert(host.cleared==1 && !host.waiting && !host.eventKey && !host.sleeps);
        assert(nx_irq::tb710::totals.raced==1 && nx_irq::tb710::totals.registered==1);
    }
    for(unsigned unsafe=0;unsafe<=3;++unsafe){
        qualify();++ring.issued;host.unsafe=unsafe;host.refuseWait=unsafe==0;
        host.event=[](){ring.done=ring.issued;};
        Client c;
        assert(wait(&c,4,1000)==kIOReturnSuccess);
        assert(!host.waiting && !host.eventKey && !host.sleeps && host.polls==1);
        assert(nx_irq::tb710::totals.refused==1);
    }
    puts("PASS TB710 IRQ health, 18 failures, 4 registration races and 4 wait fallbacks");
    for(unsigned i=0;i<17;++i){
        reset();host.staleReads=i;nx_irq::install();
        assert(enabled()==(i<=14));
        assert(host.routeWrites==(i>=8 ? 2u : 1u));
        assert(host.routeReads<=16 && host.acks==unsigned(i<=14));
    }
    for(unsigned i=0;i<11;++i){
        reset();
        switch(i){
        case 0:host.ctl=2;break;
        case 1:host.ctl=16;break;
        case 2:host.rwp=32;break;
        case 3:host.rwp=31;break;
        case 4:host.firstWriteLost=true;break;
        case 5:host.alternate=true;break;
        case 6:host.forceBits=1ull<<31;break;
        case 7:host.forceBits=1ull<<32;break;
        case 8:host.forceBits=0x2000000001000000ull;break;
        case 9:host.forceBits=0x100;break;
        case 10:host.forceBits=~0ull;break;
        }
        nx_irq::install();
        assert(enabled()==(i==3 || i==4 || i==8));
        assert(host.routeReads<=16 && host.routeWrites<=2);
        if(i<3)assert(!host.routeWrites && !host.acks && !gSpiUsed);
        if(i==4)assert(host.routeWrites==2 && host.routeReads==10);
        if(i>=5 && i!=8)assert(!host.acks && nx_irq::failure==nx_irq::Prime);
    }
    puts("PASS 28 GICD ARE, RWP, IROUTER, IRM, affinity and dropped-write cases");
    for(unsigned i=0;i<16;++i) {
        reset();
        switch(i) {
        case 0:gCoreSeen=0x7e;break;
        case 1:gCoreOnlineMask=0x7e;break;
        case 2:gCoreAffinity[0]=0x100;break;
        case 3:armcpu_core_timer[0]=0;break;
        case 4:host.typer=0;break;
        case 5:host.typer=~0ull;break;
        case 6:host.typer=0x10000000010ull;break;
        case 7:host.frameWake=4;break;
        case 8:host.frameEnable=0;break;
        case 9:host.noProof=true;break;
        case 10:host.mpidr=0x81000100u;break;
        case 11:host.mpidr=0x81000200u;break;
        case 12:host.noActive=true;break;
        case 13:host.activeStuck=true;break;
        case 14:host.status=0;break;
        case 15:gSleepEnabled=true;break;
        }
        nx_irq::install();
        assert(!enabled() && !host.acks && !host.queue && !nx_irq::active());
        if(i==9 || i==13)assert(host.delay==500);
    }
    install();host.mpidr=0x81000200u;++ring.issued;raise();run();
    assert(!enabled() && !nx_irq::active() && submit.prefix==2 && host.acks==1);
    reset();host.lostHardMasks=1;nx_irq::install();
    assert(enabled() && host.hardMasks==2 && host.acks==1);
    puts("PASS 18 CPU0 identity, admission, live IAR, EOI, retry and wrong-core cases");
    unsigned variants=0;
    for(unsigned busy=0;busy<=14;++busy)for(unsigned lag=0;lag<=14;++lag){
        reset();host.busy=busy;host.lag=lag;nx_irq::install();
        bool armed=busy+lag<=12;
        assert(enabled()==armed && (nx_irq::state()==nx_irq::Armed)==armed);
        assert(host.acks==unsigned(busy<=12) && host.delay<=12);
        if(busy>12)assert(!host.reads && !nx_irq::owned);
        ++variants;
    }
    for(unsigned busy=0;busy<=5;++busy)for(unsigned lag=0;lag<=5;++lag){
        qualify();host.busy=busy;host.lag=lag;
        unsigned before=host.acks, prior=host.reads;
        ++ring.issued;raise();run();
        bool accepted=busy+lag<=3;
        assert(enabled()==accepted && nx_irq::active()==accepted);
        assert(host.acks-before==unsigned(busy<=3) && host.delay<=3);
        if(busy>3)assert(host.reads==prior);
        assert(submit.prefix==unsigned(accepted ? 4 : 3));
        ++variants;
    }
    for(unsigned trial=0;trial<6;++trial){
        reset();
        if(trial==0)host.failedGmu=true;
        if(trial==1)host.gx=1;
        if(trial==2)host.gx=2;
        if(trial==3)host.drop=1;
        if(trial==4)host.drop=2;
        if(trial==5){host.foreign=true;host.lag=5;}
        nx_irq::install();
        assert(!nx_irq::active() && !enabled() && !host.delay);
        if(trial<5)assert(!host.reads && !host.acks);
        else assert(host.acks==1 && host.status==(Cp|2));
        ++variants;
    }
    printf("PASS %u AHB and W1C variants with shared bounded retries and no repeated W1C\n",variants);
    for(unsigned fault=0;fault<27;++fault){
        reset();
        switch(fault){
        case 0:host.arg=0;break;
        case 1:host.arg=2;break;
        case 2:info.chip_id=0;break;
        case 3:submit.two=true;break;
        case 4:host.noAlloc=true;break;
        case 5:armcpu_gic_ready=0;break;
        case 6:gSpiUsed=ARMCPU_SPI_SLOTS;break;
        case 7:gSpiRoutes[Line]=2;break;
        case 8:host.regs[(0x100+Word)/4]=Bit;break;
        case 9:host.regs[(0x300+Word)/4]=Bit;break;
        case 10:host.wrongGroup=true;break;
        case 11:host.wrongPriority=true;break;
        case 12:host.wrongRouter=true;break;
        case 13:gCoreAffinity[0]=0x100;break;
        case 14:host.status=Cp|2;break;
        case 15:host.mask=0;break;
        case 16:host.stuck=true;break;
        case 17:host.badWrite=true;break;
        case 18:host.unmaskFail=true;break;
        case 19:host.early=true;break;
        case 20:g.wake_by_interrupt=false;break;
        case 21:g.retire_in_flight=true;break;
        case 22:ring.done=0;break;
        case 23:host.badWait=true;break;
        case 24:nxGpuClosing=1;break;
        case 25:host.badStatus=true;break;
        case 26:host.maskFail=true;break;
        }
        nx_irq::install();
        assert(!nx_irq::active() && nx_irq::state()!=nx_irq::Armed && !host.queue);
        assert(enabled()==(fault==8 || fault==26));
        if(fault<=15)assert(!host.acks);
        if(fault==26){
            assert(nx769j_resident_gpu_drain(99)==0);
            host.maskFail=false;assert(nx769j_resident_gpu_drain(99)==1);
        }
    }
    for(unsigned fault=0;fault<15;++fault){
        qualify();++ring.issued;host.status=Cp;ring.done=ring.issued;
        switch(fault){
        case 0:++submit.epoch;break;
        case 1:host.mask=0;break;
        case 2:ring.failed=true;break;
        case 3:ring.done--;break;
        case 4:ring.done++;break;
        case 5:submit.dead=true;break;
        case 6:host.status|=2;break;
        case 7:host.status=0;break;
        case 8:host.stuck=true;break;
        case 9:host.badWrite=true;break;
        case 10:host.badStatus=true;break;
        case 11:host.maskFail=true;break;
        case 12:host.unmaskFail=true;break;
        case 13:nxGpuClosing=1;break;
        case 14:vm.bad=true;break;
        }
        unsigned ack=host.acks;
        callPrimary();
        for(unsigned i=0;i<100;++i)callPrimary();
        assert(host.burst==2 && host.queue && host.acks==ack);
        host.maskFail=false;run();
        assert(!enabled() && !nx_irq::active() && nx_irq::state()==nx_irq::Closed && submit.prefix==3);
        if(fault!=8 && fault!=9 && fault!=12)assert(host.acks==ack);
        callPrimary();assert(!host.queue);
    }
    qualify();
    FenceWaiter late{5,true,nullptr,nullptr},first{4,true,&late,nullptr};late.prev=&first;g.waiters=&first;
    const unsigned hints=host.unlockHints;
    ring.issued=4;raise();
    host.onAcquire=[](){
        assert(submit.prefix==3 && host.highest==3 && g.retire_in_flight && !host.woken);
        ++ring.issued;raise();
    };
    run();
    assert(host.queue && host.woken==1 && !first.armed && late.armed && host.highest==4);
    assert(host.unlockHints==hints+1);
    host.onAcquire=nullptr;run();
    assert(!host.queue && !late.armed && host.woken==2 && host.highest==5);
    assert(host.unlockHints==hints+2);
    g.waiters=nullptr;
    for(unsigned i=0;i<4096;++i){
        ring.issued+=1+(i%5);raise();run();
        assert(nx_irq::active() && host.highest==ring.issued);
    }
    qualify();++ring.issued;raise();stop();const auto reads=host.reads;run();callPrimary();
    assert(host.reads==reads && !host.queue && !enabled() && !nx_irq::active());
    qualify();++ring.issued;raise();assert(nx769j_resident_gpu_drain(99)==1);
    run();assert(!enabled() && nx769j_gpu_admission_closed());
    qualify();++ring.issued;raise();
    host.onAcquire=[](){
        assert(nx769j_resident_gpu_drain(1)==0 && !enabled());
        assert(g.retire_in_flight && submit.prefix==3);
    };
    run();assert(nx769j_resident_gpu_drain(10)==1 && submit.prefix==4 && !nx_irq::active());
    unsigned tests=0;
    for(unsigned race=0;race<8;++race){
        for(unsigned us : {0u,1u,19u,20u,199u,200u,201u,3199u,3200u,3201u,9999u}){
            qualify();++ring.issued;
            Client client;
            switch(race){
            case 0:host.mark=1;host.event=[](){raise();run();};break;
            case 1:host.event=[](){raise();run();};break;
            case 2:host.event=[](){ring.done=ring.issued;};break;
            case 3:host.event=[](){stop();ring.done=ring.issued;};break;
            case 4:host.event=[](){raise();stop();run();};break;
            case 5:break;
            case 6:raise();run();break;
            case 7:host.event=[](){raise();host.status|=2;run();};break;
            }
            auto rc=wait(&client,4,us);
            assert(rc==((race==6 || (race!=5 && us)) ? kIOReturnSuccess : kIOReturnTimeout));
            assert(host.displays==unsigned(rc==0) && host.dispatch==1 && host.time<=us+19);
            if(!us || race==0 || race==6)assert(!host.sleeps);
            if(race==5 && us>3200)assert(host.sleeps==16 && host.polls && nx_irq::fallbacks==1);
            ++tests;
        }
    }
    qualify();Client c;assert(wait(&c,0,100)==kIOReturnBadArgument);
    assert(wait(&c,UINT64_MAX,100)==kIOReturnBadArgument);
    assert(wait(&c,4,100)==kIOReturnBadArgument);
    assert(!host.displays && !host.sleeps);
    ++ring.issued;submit.retiring=true;g.retire_in_flight=true;
    assert(wait(&c,4,0)==kIOReturnTimeout && !host.displays);
    printf("PASS 27 setup failures, 15 IRQ failures, 4096 coalesced bursts, %u waiter races, invalid fences, recovery and drain\n",tests);
}
