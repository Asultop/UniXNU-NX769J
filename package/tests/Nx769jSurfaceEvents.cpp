// SPDX-License-Identifier: BSD-2-Clause-Patent
// Kernel API mocks for the production event implementation. No device calls.
#include <algorithm>
#include <array>
#include <atomic>
#include <cassert>
#include <chrono>
#include <condition_variable>
#include <cstring>
#include <iostream>
#include <map>
#include <mutex>
#include <thread>
#include <vector>
#ifdef _WIN32
static void bzero(void *p, size_t n) { std::memset(p, 0, n); }
#endif

using IOReturn = int;
using mach_port_name_t = uint32_t;
using io_user_reference_t = uint64_t;
using OSAsyncReference64 = io_user_reference_t[8];
struct ipc_port { uint64_t padding; };
using mach_port_t=ipc_port*;
static ipc_port wakePorts[128];
static constexpr mach_port_t IPC_PORT_NULL=nullptr;
static const auto IPC_PORT_DEAD=reinterpret_cast<mach_port_t>(UINTPTR_MAX);
static bool IPC_PORT_VALID(mach_port_t p){return p && p!=IPC_PORT_DEAD;}
static constexpr uint64_t kIOUCAsync64Flag=1;
static unsigned wakeNumber(uint64_t raw) {
    assert(raw & kIOUCAsync64Flag);
    auto p=reinterpret_cast<mach_port_t>(raw & ~uint64_t(3));
    assert(IPC_PORT_VALID(p) && p>=wakePorts && p<wakePorts+128);
    return unsigned(p-wakePorts);
}
struct Task;
using task_t = Task *;
thread_local task_t self;
static task_t current_task() {return self;}
constexpr task_t kernel_task = nullptr;
enum { kIOReturnSuccess=0,kIOReturnNoMemory,kIOReturnNotOpen,kIOReturnNoResources,
       kIOReturnUnsupported,kIOReturnBadArgument,kIOReturnNotFound,kIOReturnExclusiveAccess,
       kIOReturnNotPermitted,kIOReturnTimeout,kIOReturnAborted,kIOReturnIPCError };
enum { kIOMapReadOnly=1,kIOMapAnywhere=2,kIODirectionInOut=3,kIOMemoryKernelUserShared=4,
       kMillisecondScale=1000,THREAD_AWAKENED=0,THREAD_ABORTSAFE=1,THREAD_TIMED_OUT=2,
       THREAD_INTERRUPTED=3 };
constexpr unsigned page_size = 4096;
static std::atomic<int> objects, mapped, wires, sleeps, messages;
static std::atomic<unsigned> releases, migRejected, timedOut, attempts;
static constexpr IOReturn MACH_SEND_TIMED_OUT=0x10000004;
static std::atomic<uint64_t> clockOffset;
static std::atomic<bool> failGate, failPage, failMap, failPort, shortMap, interruptWait;
static std::atomic<bool> pauseDelivery, enteredDelivery, failDelivery;
static std::atomic<unsigned> inFlight, highWater;
static std::mutex pauseMutex;
static std::condition_variable pauseCV;
static void resumeDelivery(){
    { std::lock_guard<std::mutex> lock(pauseMutex);pauseDelivery=false; }
    pauseCV.notify_all();
}
static thread_local unsigned spurious, conversions, indefiniteSleeps;
static thread_local uint64_t observedDeadline;
static void (*onExport)();
static void (*onMap)();
static bool rejectInit;
static thread_local bool locked;
struct IOLock {
    std::mutex mutex;
    std::map<void*,std::condition_variable> channels;
    std::vector<void*> wakeTargets;
};
static IOLock *IOLockAlloc() { assert(!locked);return failGate?nullptr:new IOLock; }
static void IOLockFree(IOLock *l) { assert(!locked);delete l; }
static void IOLockLock(IOLock *l) {assert(!locked);l->mutex.lock();locked=true;}
static void IOLockUnlock(IOLock *l) {assert(locked);locked=false;l->mutex.unlock();}
static uint64_t mach_absolute_time() {
    return std::chrono::duration_cast<std::chrono::microseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count()+clockOffset;
}
static void clock_interval_to_deadline(uint32_t n,int unit,uint64_t *d) {
    assert(unit==kMillisecondScale);++conversions;*d=mach_absolute_time()+uint64_t(n)*1000;
}
[[maybe_unused]] static int IOLockSleep(IOLock *l,void *key,uint32_t how) {
    assert(locked && key && how==THREAD_ABORTSAFE);
    ++sleeps;++indefiniteSleeps;
    if(spurious){--spurious;return THREAD_AWAKENED;}
    if(interruptWait)return THREAD_INTERRUPTED;
    std::unique_lock<std::mutex> guard(l->mutex,std::adopt_lock);
    l->channels[key].wait(guard);
    guard.release();
    return THREAD_AWAKENED;
}
static int IOLockSleepDeadline(IOLock *l,void *key,uint64_t deadline,int how) {
    assert(locked && how==THREAD_ABORTSAFE);
    ++sleeps;
    if(spurious){
        if(!observedDeadline)observedDeadline=deadline;
        assert(observedDeadline==deadline);
        --spurious;
        return THREAD_AWAKENED;
    }
    if (interruptWait) return THREAD_INTERRUPTED;
    std::unique_lock<std::mutex> guard(l->mutex,std::adopt_lock);
    auto st=l->channels[key].wait_until(guard,std::chrono::steady_clock::time_point(std::chrono::microseconds(deadline)));
    guard.release();
    return st==std::cv_status::timeout ? THREAD_TIMED_OUT:THREAD_AWAKENED;
}
static void IOLockWakeup(IOLock *l,void *key,bool one) {
    assert(locked && !one && key);
    l->wakeTargets.push_back(key);
    l->channels[key].notify_all();
}
using thread_call_param_t=void *;
using Callback=void (*)(void*,void*);
struct Timer {Callback action;bool queued=false;uint64_t deadline=0;};
using thread_call_t=Timer *;
enum { THREAD_CALL_PRIORITY_USER=2,THREAD_CALL_OPTIONS_ONCE=1 };
static bool failTimer;
static thread_call_t thread_call_allocate_with_options(Callback fn,void *context,int priority,int options){
    assert(!locked && !context && priority==THREAD_CALL_PRIORITY_USER && options==THREAD_CALL_OPTIONS_ONCE);
    return failTimer?nullptr:new Timer{fn};
}
static bool thread_call_free(thread_call_t t){assert(!locked && !t->queued);delete t;return true;}
static bool thread_call_enter_delayed(thread_call_t t,uint64_t d){
    assert(locked && t && d);
    bool was=t->queued;t->deadline=d;t->queued=true;return was;
}
static bool thread_call_cancel(thread_call_t t){
    assert(locked && t);bool was=t->queued;t->queued=false;return was;
}
#define OSDeclareDefaultStructors(T)
#define OSDefineMetaClassAndStructors(T,U)
#define APPLE_KEXT_OVERRIDE override
#define OSTypeAlloc(T) new T
#define OSDynamicCast(T,p) dynamic_cast<T*>(p)
#define OSSafeReleaseNULL(p) do { if(p) { (p)->release(); (p)=nullptr; } } while (0)
#define IOLog(...) do{assert(!locked);}while(0)
struct OSObject {
    std::atomic<int> refs{1};
    OSObject(){assert(!locked);++objects;}
    virtual ~OSObject(){assert(!locked);--objects;}
    void retain(){assert(refs++>0);}
    void release(){assert(!locked);if(!--refs){free();delete this;}}
    virtual bool init(){return !rejectInit;}
    virtual void free(){}
};
struct IOMemoryMap : OSObject {
    uintptr_t address;
    OSObject *source;
    unsigned length;
    explicit IOMemoryMap(OSObject *p,uintptr_t base):address(base),source(p),length(shortMap?1:page_size){
        p->retain();++mapped;
    }
    ~IOMemoryMap() override {--mapped;source->release();}
    uint64_t getAddress(){return address;}
    unsigned getLength(){return length;}
};
struct IOBufferMemoryDescriptor : OSObject {
    alignas(4096) uint64_t page[page_size/8];
    IOBufferMemoryDescriptor(){memset(page,0xcc,sizeof(page));}
    static IOBufferMemoryDescriptor *inTaskWithOptions(task_t t,unsigned flags,unsigned size,unsigned align){
        assert(!t&&size==page_size&&align==size&&flags==(kIODirectionInOut|kIOMemoryKernelUserShared));
        return failPage?nullptr:new IOBufferMemoryDescriptor;
    }
    void *getBytesNoCopy(){return page;}
    unsigned getLength(){return sizeof(page);}
    IOMemoryMap *createMappingInTask(task_t t,unsigned addr,unsigned flags) {
        assert(!locked&&t==self&&addr==0&&flags==(kIOMapReadOnly|kIOMapAnywhere));
        if(onMap)onMap();
        return failMap?nullptr:new IOMemoryMap(this,uintptr_t(page));
    }
};
struct Task {
    std::mutex mu;
    std::map<mach_port_name_t,OSObject*> ports;
    unsigned next=50;
    unsigned insert(OSObject *obj){
        std::lock_guard<std::mutex> lock(mu);
        obj->retain();ports.emplace(++next,obj);return next;
    }
    OSObject *get(unsigned name){
        std::lock_guard<std::mutex> lock(mu);
        auto i=ports.find(name);
        if(i==ports.end())return nullptr;
        i->second->retain();return i->second;
    }
    void drop(unsigned name){
        OSObject *obj=nullptr;
        {std::lock_guard<std::mutex> lock(mu);obj=ports.at(name);ports.erase(name);}
        obj->release();
    }
    unsigned share(unsigned name,Task& to){auto *o=get(name);assert(o);auto n=to.insert(o);o->release();return n;}
    ~Task(){assert(ports.empty());}
};
struct IOExternalMethodArguments {
    uint32_t scalarInputCount=0,scalarOutputCount=0;
    uint64_t *scalarInput=nullptr,*scalarOutput=nullptr;
    void *structureInputDescriptor=nullptr,*structureOutputDescriptor=nullptr;
    uint32_t structureInputSize=0,structureOutputSize=0;
    OSObject **structureVariableOutputData=nullptr;
    uint32_t structureOutputDescriptorSize=0;
    mach_port_t asyncWakePort=IPC_PORT_NULL;
    uint64_t *asyncReference=nullptr;
    unsigned asyncReferenceCount=0;
};
struct IOUserClient {
    static IOReturn copyObjectForPortNameInTask(task_t t,unsigned name,OSObject **out){
        assert(!locked&&t==self);*out=t->get(name);return *out?0:kIOReturnIPCError;
    }
    static IOReturn copyPortNameForObjectInTask(task_t t,OSObject*o,unsigned *n){
        assert(!locked&&t==self);
        if(!failPort)*n=t->insert(o);
        if(onExport)onExport();
        return 0;
    }
    static void adjustPortNameReferencesInTask(task_t t,unsigned name,int d){
        assert(!locked&&t==self&&d==-1); t->drop(name);
    }
    static void releaseAsyncReference64(OSAsyncReference64 ref){
        assert(!locked&&wakeNumber(ref[0])&&ref[1]&&ref[2]&&wires-->0);
        ++releases;
    }
};
#include "../display/Nx769jSurfaceEvents.inc"
using namespace nx_events;
using Reply=std::array<uint64_t,4>;
static bool fireTimer(){
    IOLockLock(gate);
    auto *t=worker;
    if(!t || !t->queued){IOLockUnlock(gate);return false;}
    uint64_t now=mach_absolute_time();
    if(t->deadline>now)clockOffset+=t->deadline-now;
    t->queued=false;
    IOLockUnlock(gate);
    t->action(nullptr,nullptr);
    return true;
}
static std::mutex msgLock;
static std::vector<std::array<uint64_t,5>> received;
static IOReturn sendMsg(OSAsyncReference64 ref,io_user_reference_t *args){
    assert(!locked&&ref[0]&&ref[1]&&ref[2]&&!ref[3]&&!ref[7]&&wires>0);
    unsigned active=++inFlight,old=highWater;
    while(old<active && !highWater.compare_exchange_weak(old,active)){}
    if(pauseDelivery){
        std::unique_lock<std::mutex> lock(pauseMutex);
        enteredDelivery=true;
        pauseCV.wait(lock,[]{return !pauseDelivery;});
        assert(wires>0);
    }
    --inFlight;
    ++attempts;
    if(timedOut){--timedOut;return MACH_SEND_TIMED_OUT;}
    if(failDelivery)return kIOReturnNoResources;
    std::lock_guard<std::mutex> lock(msgLock);
    ++messages;
    received.push_back({wakeNumber(ref[0]),ref[2],args[0],args[1],args[2]});
    ref[3]=999; // the IOKit transport is allowed to annotate its local reference
    return 0;
}
static int call(Client& c,unsigned op,std::initializer_list<uint64_t> in,Reply *reply=nullptr){
    std::vector<uint64_t> v(in);
    IOExternalMethodArguments a;
    a.scalarInput=v.data();a.scalarInputCount=v.size();
    if(reply){a.scalarOutput=reply->data();a.scalarOutputCount=op==36?2:4;}
    return c.call(op,&a,sendMsg);
}
static int subscribe(Client &c,uint64_t key,unsigned n=3,uint64_t port=44){
    assert(port<128 || port==UINT64_MAX);
    auto wake=port==UINT64_MAX?IPC_PORT_DEAD:(port?&wakePorts[port]:IPC_PORT_NULL);
    OSAsyncReference64 ref={uintptr_t(wake)|kIOUCAsync64Flag,2,key};
    IOExternalMethodArguments a;
    a.asyncWakePort=wake;a.asyncReference=ref;a.asyncReferenceCount=n;
    if(IPC_PORT_VALID(wake))++wires;
    int r=c.call(40,&a,sendMsg);
    if(r && IPC_PORT_VALID(wake)){--wires;++migRejected;} // MIG reclaims the valid, unconsumed send right.
    return r;
}
static Reply make(Client& c){
    Reply value{};
    assert(!call(c,36,{0},&value)&&value[0]&&value[1]&&!(value[1]&(page_size-1)));
    auto *data=reinterpret_cast<uint64_t*>(value[1]);
    for(unsigned i=0;i<page_size/8;i++)assert(data[i]==0);
    return value;
}
static void clean(){
    assert(!wires&&!objects&&!mapped&&!sleeping&&!pending&&!sending&&!inFlight&&!armed);
    assert(!worker || !worker->queued);
    for(auto *e:tokens)assert(!e);
    for(auto &l:listeners)assert(!l.owner&&!l.pins);
    for(auto &w:watches)assert(!w.event);
    for(auto &v:views)assert(!v.map);
    for(auto &s:sleepers)assert(!s.owner && !s.event);
}
static Client *closing;
static void closeHook(){closing->close();}
static void basics(){
    Task t,u;self=&t;
    Client c{},peer{};
    failGate=true;assert(!c.open(&t));failGate=false;
    assert(c.open(&t)&&!c.open(&t)&&peer.open(&u));
    Reply r{};
    assert(call(c,37,{})==kIOReturnUnsupported);
    assert(call(c,36,{1},&r)==kIOReturnUnsupported);
    assert(call(c,36,{0})==kIOReturnBadArgument);
    assert(call(peer,36,{0},&r)==kIOReturnNotPermitted);
    assert(call(c,38,{UINT64_C(0x100000001)},&r)==kIOReturnBadArgument);
    assert(call(c,38,{0},&r)==kIOReturnBadArgument);
    IOExternalMethodArguments invalid;
    invalid.structureInputSize=1;
    assert(c.call(40,&invalid,sendMsg)==kIOReturnBadArgument);
    assert(subscribe(c,3,2)==kIOReturnBadArgument && !wires);
    assert(subscribe(c,0)==kIOReturnBadArgument && !wires);
    assert(subscribe(c,3,3,0)==kIOReturnBadArgument && !wires);
    assert(subscribe(c,3,3,UINT64_MAX)==kIOReturnBadArgument && !wires);
    assert(!releases && migRejected==2);
    failTimer=true;
    assert(subscribe(c,3)==kIOReturnNoMemory && !wires && !releases && migRejected==3);
    failTimer=false;
    rejectInit=true;assert(call(c,36,{0},&r)==kIOReturnNoMemory);rejectInit=false;
    failPage=true;assert(call(c,36,{0},&r)==kIOReturnNoMemory);failPage=false;
    failMap=true;assert(call(c,36,{0},&r)==kIOReturnNoMemory);failMap=false;
    shortMap=true;assert(call(c,36,{0},&r)==kIOReturnNoMemory);shortMap=false;
    failPort=true;assert(call(c,36,{0},&r)==kIOReturnNoResources);failPort=false;
    clean();
    OSObject *wrong=new OSObject;auto bad=t.insert(wrong);wrong->release();
    assert(call(c,38,{bad},&r)==kIOReturnBadArgument);t.drop(bad);
    auto value=make(c);auto n=value[0];
    assert(!call(c,38,{n},&r)&&r[0]==0&&r[1]==value[1]&&r[2]&&r[3]==0&&mapped==1);
    assert(c.wait(n,1,0)==kIOReturnTimeout && c.wait(n,0,0)==0);
    assert(c.wait(n,1,uint64_t(UINT32_MAX)+1)==kIOReturnUnsupported);
    const unsigned converted=conversions;
    assert(!c.wait(n,0,UINT64_MAX)&&!indefiniteSleeps);
    interruptWait=true;spurious=4;
    assert(c.wait(n,1,UINT64_MAX)==kIOReturnAborted);
    assert(indefiniteSleeps==5 && conversions==converted);
    interruptWait=false;
    assert(c.wait(n,1,2)==kIOReturnTimeout);
    spurious=12;
    interruptWait=true;assert(c.wait(n,1,100)==kIOReturnAborted);interruptWait=false;
    assert(!spurious&&observedDeadline);
    self=&u;
    Reply other{};
    assert(call(peer,38,{n},&other)==kIOReturnBadArgument);
    auto n2=t.share(n,u);
    assert(!call(peer,38,{n2},&other)&&other[2]==r[2]&&mapped==2);
    assert(c.signal(n,3,sendMsg)==kIOReturnNotPermitted);
    assert(!peer.signal(n2,5,sendMsg));
    assert(peer.signal(n2,4,sendMsg)==kIOReturnBadArgument);
    assert(*reinterpret_cast<uint64_t*>(value[1])==5);
    t.drop(n);c.close();assert(mapped==1);
    assert(!peer.wait(n2,5,0));u.drop(n2);assert(mapped==0);
    assert(peer.signal(n2,6,sendMsg)==kIOReturnBadArgument);peer.close();clean();
    for (int i=0;i<2;++i) {
        Client race{};assert(race.open(&u));closing=&race;
        (i?onMap:onExport)=closeHook;
        Reply no{};
        assert(call(race,36,{0},&no)==kIOReturnNotOpen);
        onExport=onMap=nullptr;
        assert(!no[0]&&!no[1]&&u.ports.empty());race.close();clean();
    }
}

static void listenersAndQuotas(){
    Task t;self=&t;Client a{},b{};assert(a.open(&t)&&b.open(&t));
    auto val=make(a);auto n=val[0];
    assert(!subscribe(a,7)&&wires==1);
    assert(subscribe(a,7)==kIOReturnExclusiveAccess&&wires==1);
    assert(call(b,39,{n,7,33,44,5})==kIOReturnNotFound);
    assert(!subscribe(b,7,3,81));
    assert(!call(a,39,{n,7,33,55,0})&&messages==1);
    assert((received.back()==std::array<uint64_t,5>{44,7,55,33,0}));
    assert(!call(a,39,{n,7,34,56,3}));
    assert(!call(b,39,{n,7,35,57,4}));
    assert(!a.signal(n,2,sendMsg)&&messages==1);
    assert(!a.signal(n,3,sendMsg)&&messages==2);
    assert((received.back()==std::array<uint64_t,5>{44,7,56,34,3}));
    assert(!a.signal(n,3,sendMsg)&&messages==2);
    assert(!a.signal(n,10,sendMsg)&&messages==3);
    assert((received.back()==std::array<uint64_t,5>{81,7,57,35,4}));
    failDelivery=true;
    assert(call(a,39,{n,7,34,56,1})==kIOReturnNoResources);
    assert(!call(a,39,{n,7,34,56,12}));
    assert(a.signal(n,12,sendMsg)==kIOReturnNoResources);
    assert(messages==3&&!pending&&!sending&&!a.wait(n,12,0));
    failDelivery=false;
    for(unsigned k=0;k<watchPerClient;++k)assert(!call(b,39,{n,7,1,2,19+k}));
    assert(call(b,39,{n,7,1,2,99})==kIOReturnNoResources);
    assert(!call(b,41,{7})&&wires==1&&!pending);
    assert(call(b,41,{7})==kIOReturnNotFound);
    assert(!a.signal(n,999,sendMsg)&&messages==3);
    for(unsigned k=1;k<listenerPerClient;++k)assert(!subscribe(a,7+k));
    assert(subscribe(a,6)==kIOReturnNoResources);
    assert(!call(a,39,{n,7,34,56,1000}));
    t.drop(n);assert(mapped==1); // watch retained the event until close
    a.close();b.close();clean();
    Client several[7]{};
    std::vector<unsigned> names;
    for(auto &c:several)assert(c.open(&t));
    for(unsigned i=0;i<4;++i){
        for(unsigned j=0;j<eventPerClient;++j)names.push_back(make(several[i])[0]);
        Reply x{};assert(call(several[i],36,{0},&x)==kIOReturnNoResources);
    }
    Reply out{};
    assert(call(several[4],36,{0},&out)==kIOReturnNoResources);
    for(unsigned i:{4u,5u})
        for(unsigned j=0;j<viewPerClient;++j)assert(!call(several[i],38,{names[j]},&out));
    assert(call(several[4],38,{names[viewPerClient]},&out)==kIOReturnNoResources);
    assert(mapped==int(viewLimit));
    assert(call(several[6],38,{names[0]},&out)==kIOReturnNoResources);
    assert(!call(several[0],38,{names[0]},&out));
    for(auto &c:several)c.close();
    for(auto p:names)t.drop(p);
    clean();
}
template<class F> static void until(F f) {
    uint64_t until=mach_absolute_time()+8000000;
    while(!f()){assert(mach_absolute_time()<until);std::this_thread::yield();}
}
static void races(){
    Task t;self=&t;Client a{},b{};assert(a.open(&t)&&b.open(&t));
    auto val=make(a);auto n=val[0];
    const auto times=sleeps.load();
    std::thread sleeper([&]{self=&t;assert(b.wait(n,1000,10000)==kIOReturnAborted);});
    until([&]{return sleeps>times;});
    assert(!a.signal(n,2,sendMsg));
    until([&]{return sleeps>times+1;});
    b.close();sleeper.join();
    auto before=sleeps.load();
    std::thread reached([&]{self=&t;assert(!a.wait(n,3,5000));});
    until([&]{return sleeps>before;});
    assert(!a.signal(n,3,sendMsg));reached.join();
    assert(!subscribe(a,8));
    assert(!call(a,39,{n,8,35,57,5}));
    assert(!call(a,39,{n,8,37,58,5}));
    enteredDelivery=false;pauseDelivery=true;
    auto previous=messages.load();
    std::thread signaler([&]{self=&t;assert(!a.signal(n,5,sendMsg));});
    until([&]{return enteredDelivery.load();});
    assert(!call(a,41,{8})&&wires==1);
    assert(!pending&&sending==1);
    a.close();assert(wires==1);
    resumeDelivery();signaler.join();
    assert(messages==previous+1&&!wires);
    t.drop(n);clean();
    Client c{},d{};assert(c.open(&t)&&d.open(&t));
    val=make(c);n=val[0];
    assert(!subscribe(d,99));
    auto start=messages.load();
    for(unsigned i=1;i<=200;++i){
        std::thread poster([&]{self=&t;assert(!call(d,39,{n,99,8,9,i}));});
        std::thread signal([&]{self=&t;assert(!c.signal(n,i,sendMsg));});
        poster.join();signal.join();
        assert(messages==start+int(i)&&!pending&&!sending);
    }
    std::vector<std::thread> maps;
    for(unsigned i=0;i<8;++i)maps.emplace_back([&]{
        self=&t;
        for(unsigned j=0;j<500;++j){
            Reply out{};assert(!call(d,38,{n},&out)&&out[2]&&out[1]==val[1]);
        }
    });
    for(auto &th:maps)th.join();
    assert(mapped==2);c.close();d.close();t.drop(n);clean();
}
static void rejectOutputVariants(){
    Task t;self=&t;Client a{},b{};assert(a.open(&t)&&b.open(&t));
    auto n=make(a)[0];
    assert(!subscribe(b,24));
    const unsigned initial=releases;
    const auto sent=attempts.load();
    for(bool variable:{false,true})for(unsigned op:{36u,38u,39u,40u,41u}){
        IOExternalMethodArguments arg;
        OSObject *placeholder=nullptr;
        if(variable)arg.structureVariableOutputData=&placeholder;
        else arg.structureOutputDescriptorSize=1;
        uint64_t inputs[5]={n,24,5,6,0};
        if(op==36)inputs[0]=0;
        if(op==41)inputs[0]=24;
        arg.scalarInput=inputs;
        arg.scalarInputCount=op==39?5:1;
        Reply reply{99,99,99,99};
        arg.scalarOutput=reply.data();
        arg.scalarOutputCount=op==36?2:(op==38?4:0);
        OSAsyncReference64 ref={uintptr_t(&wakePorts[33])|kIOUCAsync64Flag,2,25};
        if(op==40){
            arg.scalarInputCount=0;
            arg.asyncWakePort=&wakePorts[33];
            arg.asyncReference=ref;arg.asyncReferenceCount=3;
            ++wires;
        }
        const int rc=b.call(op,&arg,sendMsg);
        if(op==40&&rc){--wires;++migRejected;}
        assert(rc==kIOReturnBadArgument);
        assert(!placeholder && (reply==Reply{99,99,99,99}));
        assert(mapped==1 && t.ports.size()==1 && wires==1 && releases==initial);
        assert(!pending && !sending && attempts==sent);
    }
    assert(!call(b,41,{24}) && releases==initial+1);
    a.close();b.close();t.drop(n);clean();
}
static void globalQuotas(){
    Task t;self=&t;
    Client owners[9]{};
    for(auto &c:owners)assert(c.open(&t));
    auto n=make(owners[0])[0];
    for(unsigned k=0;k<listenerLimit;++k)
        assert(!subscribe(owners[k/listenerPerClient],k%listenerPerClient+1));
    assert(subscribe(owners[8],1)==kIOReturnNoResources);
    for(unsigned k=0;k<watchLimit;++k)
        assert(!call(owners[k/watchPerClient],39,{n,1,55,k+1,1}));
    assert(call(owners[4],39,{n,1,55,66,1})==kIOReturnNoResources);
    assert(!call(owners[0],41,{1}) && pending==watchLimit-watchPerClient);
    assert(!subscribe(owners[8],1));
    assert(!call(owners[8],39,{n,1,66,77,1}));
    for(auto &c:owners)c.close();
    t.drop(n);clean();
}
static void waitLimits(){
    Task t;self=&t;
    Client c[5]{};
    for(auto &v:c)assert(v.open(&t));
    auto n=make(c[4])[0];
    std::vector<std::thread> workers;
    std::atomic<unsigned> stopped{},done{};
    auto blocked=[]{
        IOLockLock(nx_events::gate);
        auto count=sleeping;
        IOLockUnlock(nx_events::gate);
        return count;
    };
    for(unsigned i=0;i<waitLimit;++i){
        workers.emplace_back([&,i]{
            self=&t;
            int rc=c[i/waitPerClient].wait(n,2,i%2?20000:UINT64_MAX);
            if(i<waitPerClient){assert(rc==kIOReturnAborted);++stopped;}
            else {assert(!rc);++done;}
        });
        if(i+1==waitPerClient){
            until([&]{return blocked()==waitPerClient;});
            assert(c[0].wait(n,2,100)==kIOReturnNoResources);
            assert(c[0].wait(n,2,UINT64_MAX)==kIOReturnNoResources);
        }
    }
    until([&]{return blocked()==waitLimit;});
    assert(c[4].wait(n,2,100)==kIOReturnNoResources);
    assert(c[4].wait(n,2,UINT64_MAX)==kIOReturnNoResources);
    assert(!c[4].wait(n,0,0));
    assert(!c[4].signal(n,1,sendMsg));
    c[0].close();
    until([&]{return stopped==waitPerClient;});
    assert(!done && c[0].wait(n,1,0)==kIOReturnAborted);
    assert(!c[4].signal(n,2,sendMsg));
    for(auto &w:workers)w.join();
    assert(done==waitLimit-waitPerClient);
    for(auto &v:c)v.close();
    t.drop(n);clean();
}
static void targetedWake(){
    Task t;self=&t;Client a{},b{},producer{};
    for(auto *c:{&a,&b,&producer})assert(c->open(&t));
    auto first=make(producer)[0],second=make(producer)[0];
    auto *e1=t.get(first),*e2=t.get(second);
    auto before=gate->wakeTargets.size();
    auto calls=sleeps.load();
    std::thread x([&]{
        self=&t;assert(a.wait(first,4,UINT64_MAX)==kIOReturnAborted);
        assert(indefiniteSleeps&&!conversions);
    });
    std::thread y([&]{
        self=&t;assert(!b.wait(second,UINT64_MAX,UINT64_MAX));
        assert(indefiniteSleeps&&!conversions);
    });
    until([&]{return sleeps>=calls+2;});
    a.close();x.join();
    assert(gate->wakeTargets.size()==before+1 && gate->wakeTargets.back()==e1);
    assert(!producer.signal(second,UINT64_MAX,sendMsg));y.join();
    assert(gate->wakeTargets.size()==before+2 && gate->wakeTargets.back()==e2);
    b.close();producer.close();
    e1->release();e2->release();t.drop(first);t.drop(second);clean();
}
static void retryCases(){
    Task t;self=&t;Client receiver{},sender{};
    assert(receiver.open(&t)&&sender.open(&t)&&!subscribe(receiver,3));
    auto n=make(sender)[0];
    auto before=messages.load();auto sent=attempts.load();
    timedOut=1;
    assert(call(receiver,39,{n,3,32,51,0})==MACH_SEND_TIMED_OUT);
    assert(!fireTimer()&&!pending&&attempts==sent+1&&messages==before);

    // The delayed path transfers its existing token retain across two
    // definite queue-full errors. No second signal is needed for delivery.
    auto initial=retried;
    assert(!call(receiver,39,{n,3,33,52,7}));
    timedOut=2;
    assert(sender.signal(n,7,sendMsg)==MACH_SEND_TIMED_OUT);
    assert(pending==1&&armed&&worker->queued&&messages==before);
    assert(fireTimer()&&pending==1&&retried==initial+2&&!sending);
    assert(fireTimer()&&!pending&&!armed&&messages==before+1);
    assert((received.back()==std::array<uint64_t,5>{44,3,52,33,7}));
    assert(!fireTimer()&&attempts==sent+4);
    assert(!sender.signal(n,7,sendMsg)&&messages==before+1);

    // An equal signal cannot pull forward an outstanding retry.
    assert(!call(receiver,39,{n,3,34,53,8}));
    timedOut=1;assert(sender.signal(n,8,sendMsg)==MACH_SEND_TIMED_OUT);
    sent=attempts;
    assert(!sender.signal(n,8,sendMsg)&&attempts==sent&&pending==1);
    auto rights=releases.load();
    assert(!call(receiver,41,{3})&&releases==rights+1&&!armed&&!fireTimer());
    worker->action(nullptr,nullptr); // cancellation raced a dequeued invocation
    assert(attempts==sent&&!wires);

    assert(!subscribe(receiver,3));
    assert(!call(receiver,39,{n,3,35,54,9}));
    sent=attempts;timedOut=retryLimit+1;
    auto lost=exhausted;
    assert(sender.signal(n,9,sendMsg)==MACH_SEND_TIMED_OUT);
    for(unsigned i=0;i<retryLimit;++i)assert(fireTimer());
    assert(!fireTimer()&&!pending&&!sending&&attempts==sent+1+retryLimit);
    assert(exhausted==lost+1&&messages==before+1);

    assert(!call(receiver,39,{n,3,36,55,10}));
    timedOut=2;
    assert(sender.signal(n,10,sendMsg)==MACH_SEND_TIMED_OUT);
    enteredDelivery=false;pauseDelivery=true;
    std::thread retry([]{assert(fireTimer());});
    until([]{return enteredDelivery.load();});
    receiver.close();
    assert(wires==1&&sending==1&&!pending);
    resumeDelivery();retry.join();
    assert(!wires&&!armed&&!pending&&!sending&&!fireTimer());
    sender.close();t.drop(n);clean();

    // Closing while delayed drops the last watch retain and cancels work.
    Client c{};assert(c.open(&t)&&!subscribe(c,11));
    n=make(c)[0];
    assert(!call(c,39,{n,11,37,56,1}));
    timedOut=1;assert(c.signal(n,1,sendMsg)==MACH_SEND_TIMED_OUT);
    t.drop(n);assert(mapped==1&&armed);
    c.close();assert(!fireTimer());clean();
}
// Saturate both immediate and deferred dispatch. A further signal must
// publish the value, then let an existing sender pick up the ready watch.
// A second overflow request is cancelled while waiting for a free slot.
static void saturated(bool immediate){
    Task t;self=&t;
    Client a{},b{},cancel{};
    for(auto *c:{&a,&b,&cancel}){assert(c->open(&t));assert(!subscribe(*c,8));}
    std::vector<unsigned> names;
    for(unsigned i=0;i<sendLimit;++i){
        auto n=make(a)[0];names.push_back(n);
        if(!immediate)assert(!call(a,39,{n,8,i+1,i+3000,1}));
    }
    auto extra=make(b),drop=make(cancel);
    assert(!call(b,39,{extra[0],8,111,3000+sendLimit,1}));
    assert(!call(cancel,39,{drop[0],8,222,3001+sendLimit,1}));
    highWater=0;pauseDelivery=true;
    const auto start=received.size();
    std::vector<std::thread> workers;
    for(unsigned i=0;i<sendLimit;++i)workers.emplace_back([&,i]{
        self=&t;
        if(immediate)assert(!call(a,39,{names[i],8,i+1,i+3000,0}));
        else assert(!a.signal(names[i],1,sendMsg));
    });
    until([]{return inFlight==sendLimit;});
    std::atomic<unsigned> returns{};
    for(auto n:{extra[0],drop[0]})workers.emplace_back([&,n]{
        self=&t;assert(!b.signal(n,1,sendMsg));++returns;
    });
    until([&]{return returns==2 || inFlight>sendLimit;});
    assert(inFlight<=sendLimit && highWater<=sendLimit);
    assert(!b.wait(extra[0],1,0) && !b.wait(drop[0],1,0));
    assert(call(b,39,{extra[0],8,333,4000,1})==kIOReturnNoResources);
    assert(sending==sendLimit && pending==2);
    cancel.close();
    assert(sending==sendLimit && pending==1);
    resumeDelivery();
    for(auto &w:workers)w.join();
    assert(fireTimer() && !fireTimer());
    assert(highWater==sendLimit && !sending && !pending);
    assert(received.size()==start+sendLimit+1);
    std::array<unsigned,sendLimit+1> seen{};
    for(size_t i=start;i<received.size();++i){
        auto k=received[i][2]-3000;
        assert(k<=sendLimit && ++seen[k]==1);
    }
    a.close();b.close();
    for(auto n:names)t.drop(n);
    t.drop(extra[0]);t.drop(drop[0]);clean();
}
int main(){
    basics();listenersAndQuotas();races();rejectOutputVariants();globalQuotas();waitLimits();
    targetedWake();retryCases();
    saturated(false);saturated(true);
    thread_call_free(nx_events::worker);nx_events::worker=nullptr;
    IOLockFree(nx_events::gate);nx_events::gate=nullptr;
    std::cout<<"PASS 24A446 shared events, 200 signal/notify races, 4000 import calls, "
               "wait, close, send failure, rights, limits and lifetime, "
               "per-event wake, bounded cancellable retry and 64-send saturation "
               "from both immediate and deferred paths\n";
}
