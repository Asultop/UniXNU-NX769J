// SPDX-License-Identifier: BSD-2-Clause-Patent
// Deterministic scheduler and IOKit stand-ins. The driver body is unchanged.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>


using thread_call_param_t = void *;
using thread_call_t = void (*)(void *,void *);
constexpr unsigned THREAD_CALL_PRIORITY_USER = 0, THREAD_CALL_OPTIONS_ONCE = 1;
constexpr bool kOSBooleanTrue=true, kOSBooleanFalse=false;
struct IOLock { bool held = false; };
static IOLock lock;
static unsigned mode, q6, polls, reports, inspectedCount, published, updates, withdrawn;
static uint64_t now, stamp;
static bool queued, connected, capable, charging, stale;
static unsigned terminationAttempts;
static std::string events;
static IOLock *IOLockAlloc() { return &lock; }
static void IOLockLock(IOLock *l) { assert(!l->held); l->held=true; }
static void IOLockUnlock(IOLock *l) { assert(l->held); l->held=false; }
static thread_call_t thread_call_allocate_with_options(thread_call_t callback, void *, unsigned, unsigned) {
    return callback;
}
static void thread_call_enter(thread_call_t) { assert(!lock.held); queued=true; }
static uint64_t mach_absolute_time() { return now; }
static void absolutetime_to_nanoseconds(uint64_t t,uint64_t *out) { *out=t; }
#define OSDeclareDefaultStructors(T)
#define OSDefineMetaClassAndStructors(T,P)
#define OSTypeAlloc(T) new T
#define OSSafeReleaseNULL(p) do { if (p) delete (p); (p) = nullptr; } while (0)
struct IOService {
    static IOService *getPlatform() { static IOService object; return &object; }
};
struct IOPMPowerSource {
    void setProperty(const char *name,bool value) {
        if (!std::strcmp(name,"NX769JLocalPowerStale")) stale=value;
    }
    void setProperty(const char *,const char *) {}
    void setProperty(const char *,unsigned long long,unsigned) {}
    void removeProperty(const char *) {}
    bool init() { return true; }
    bool attach(IOService *) {
        if (mode==6 && !inspectedCount) { events+="F"; return false; }
        return true;
    }
    void detach(IOService *) {}
    void setName(const char *) {}
    bool start(IOService *) {
        if (mode == 2 && !inspectedCount) { events+="F"; return false; }
        return true;
    }
    void setBatteryInstalled(bool b) { assert(b); }
    void setExternalConnected(bool b) { connected=b; }
    void setExternalChargeCapable(bool b) { capable=b; }
    void setIsCharging(bool b) { charging=b; }
    void setMaxCapacity(unsigned n) { assert(n==100); }
    void setCurrentCapacity(unsigned n) { assert(n<=100); }
    void updateStatus() { assert(!lock.held); ++updates; events+="U"; }
    void registerService() { assert(!lock.held); ++published; events+="P"; }
    bool terminate() {
        assert(!lock.held);
        ++terminationAttempts;
        if (mode==5 && terminationAttempts==1) { events+="T"; return false; }
        ++withdrawn;
        events+="W";
        return true;
    }
    void release() { delete this; }
    unsigned long long getRegistryEntryID() const { return 12; }
};
template<class... Args>
static void IOLog(const char *fmt,Args... args) {
    if (std::strstr(fmt,"LOCALPS cell_mv=")) {
        std::printf("poll=%u ",polls);
        if constexpr (sizeof...(args)) std::printf(fmt,args...);
    }
}
#define NX769J_Q6_PREPARE 1
#include "BatteryWorker.inc"
extern "C" void nx769j_q6_observe(unsigned mv, bool coherent, uint64_t sampledMs) {
    assert(sampledMs == stamp / 1000000);
    if (coherent) assert(mv >= 3000 && mv <= 4650);
    ++q6;
}
extern "C" void nx769j_report_event(bool,bool) { ++reports; }
extern "C" bool nx769j_report_start() { events+="R"; return mode!=4; }
static void missing(unsigned count=3) {
    for (unsigned i=0;i<count;++i) {
        now += 5000000000ULL;
        stamp = now;
        ++polls;
        nx769j_local_power_sample(0,nullptr,stamp);
    }
}
extern "C" void nx769j_resident_peers() {
    assert(!lock.held && inspectedCount == 0);
    ++inspectedCount;
    if (mode == 2 || mode==6) assert(events == "RF");
    else assert(events == "RUP");
    events+="I";
    // Inject three invalid observations while the peer callback is active.
    if (mode == 3) missing();
    if (mode == 5) {
        assert(connected && capable && charging && !stale);
        missing(1);
    }
}
int main(int argc,char **argv) {
    assert(argc==2);
    mode = unsigned(std::atoi(argv[1]));
    uint64_t sampled,delivered;
    unsigned mv,state,path,dc,usb;
    nx769j_scpq::Snapshot p{};
    unsigned long long a,b;
    while (std::scanf("%llu %llu %u %u %u %u %u %d %d %d %d",&a,&b,&mv,&state,&path,&dc,&usb,
               &p.plug,&p.command,&p.batifRt,&p.usbinRt)==11) {
        sampled = a; delivered = b;
        p.state=state; p.path=path; p.dc=dc; p.usb=usb;
        ++polls;
        now=delivered*1000;
        stamp=sampled*1000;
        nx769j_local_power_sample(mv,&p,stamp);
        if (queued) {
            queued=false;
            worker(nullptr,nullptr);
            if (mode==5) {
                assert(queued && !pending && terminationAttempts==1 && !withdrawn);
                assert(stale && !connected && !capable && !charging);
                queued=false;
                worker(nullptr,nullptr);
                assert(!queued && terminationAttempts==1);
                missing(1);
                assert(queued);
                queued=false;
                worker(nullptr,nullptr);
                assert(terminationAttempts==2 && withdrawn==1 && !queued);
                break;
            }
            if (mode==3) {
                assert(events=="RUPIW" && withdrawn==1 && !pending);
                assert(queued);
                queued=false;
                worker(nullptr,nullptr);
                assert(events=="RUPIW");
                break;
            }
        }
    }
    assert(!pending && !lock.held && inspectedCount==1 && published==1);
    assert(q6==polls && reports==polls && !queued);
    if (mode!=3 && mode!=5) {
        assert(updates && !withdrawn);
        missing();
        assert(queued);
        worker(nullptr,nullptr);
        assert(withdrawn==1 && inspectedCount==1);
    }
    assert(reports == polls && q6 == polls && !pending && !lock.held);
    std::printf("PASS mode=%u order=%s publications=%u observations=%u\n",mode,events.c_str(),updates,q6);
}
