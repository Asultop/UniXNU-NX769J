// SPDX-License-Identifier: BSD-2-Clause-Patent
// Compile the actual generated stages with fake callbacks and array-backed MMIO.
#include "TbResident.h"
#include "Tb710fuA750CpSource.h"
#include <atomic>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <thread>
#include <vector>

using IOReturn=int;
constexpr int kIOReturnSuccess=0,kIOReturnNotReady=1,kIOReturnIOError=2,kIOReturnTimeout=3,kIOReturnNoResources=4;
static void say(const char *,...) {}
static unsigned mmio[65536], operations, failAt, elapsed, cpStarts, progressCalls;
static unsigned cpFault;
static bool hfiHealthy() {return cpFault!=1;}
static bool smmuFault() {return cpFault==2;}
static void progress(unsigned) {++progressCalls;}
static int gpuWrite32(void *,uint32_t reg,uint32_t val) {
    assert(reg<65536);
    if (++operations==failAt) return 1;
    mmio[reg]=val;
    return 0;
}
static int gpuRead32(void *,uint32_t reg,uint32_t *val) {
    assert(reg<65536 && val);
    if (++operations==failAt) return 1;
    *val=mmio[reg];
    if ((cpFault==3 && reg==TB_CP_CP_PROTECT) ||
        (cpFault==4 && reg==TB_CP_CP_BV_RB_RPTR_ADDR) ||
        (cpFault==5 && reg==TB_CP_RBBM_INT_0_MASK) ||
        (cpFault==6 && reg==TB_CP_CP_PROTECT_STATUS)) *val^=1;
    return 0;
}
static int ringBarrier(void *) {return ++operations==failAt;}
static void PE_parse_boot_argn(const char *,unsigned *,unsigned) {}
static bool setHwcg(uint32_t *) {return cpFault!=7;}
static uint64_t mach_absolute_time(){return elapsed;}
constexpr unsigned NSEC_PER_MSEC=1000000;
static void clock_interval_to_deadline(unsigned ms,unsigned,uint64_t *t){*t=ms*1000+elapsed;}
static void IODelay(unsigned us){elapsed+=us;}
static void ringPublish() {}
static void ringAcquire() {}
static void nubFenceStatus() {}
struct NativeAdrenoRingIo {
    void *ctx;
    decltype(&gpuWrite32) write;
    decltype(&gpuRead32) read;
    decltype(&ringBarrier) barrier;
    void *notify;
    decltype(&nubFenceStatus) poll;
};
struct NativeAdrenoRingCache { void *ctx; decltype(&ringPublish) pub; decltype(&ringAcquire) acq; };
struct NativeAdrenoCpInitConfig { uint64_t sqe,pwrup; unsigned valid; };
constexpr uint32_t kGbifQsbSide0=0x3c03,kGbifQsbSideValue=0x71620;
constexpr unsigned kGpuPage=4096,kSqeMapBytes=0x15000;
struct GmuExtent {uint32_t iova,bytes;bool executable;};
#include "extents.inc"
static uint32_t backing[5][1024];
static void *gGpuKernelCpu[5]={backing[0],backing[1],backing[2],backing[3],backing[4]};
static volatile uint8_t *gCpu[5];
static GmuExtent gBuffers[5];
static int buildPwrupA750(volatile uint32_t *p,size_t bytes) {
    assert(p==backing[3] && bytes==4096);
    return cpFault==8;
}

struct NativeAdrenoRingClock {};
static NativeAdrenoRingClock commandClock(){return {};}
constexpr uint64_t GpuClientVaStart=0x100000000ULL;
constexpr int AdrenoPM4Success=0,NativeAdrenoRingFenceComplete=0,ArmSmmu4KRead=1,ArmSmmu4KWrite=2,NativeAdrenoCleanInvalidate=2;
static unsigned vmFault,vmOps,unmaps,acquires,frees,destroys,idles;
static uint64_t active;
static uint32_t dmaWord[1024];
static bool failVm() {return ++vmOps==vmFault;}
static int AdrenoPM4Type7(unsigned op,unsigned n,uint32_t *out) {
    assert(op==0x3d && n==3);*out=op;return failVm();
}
static int NativeAdrenoMaintainOwnedPages(void *p,unsigned bytes,unsigned op) {
    assert(p==dmaWord && bytes==kGpuPage && op==NativeAdrenoCleanInvalidate);
    return failVm();
}
struct NativeAdrenoMemory {
    int allocate(unsigned n,unsigned bits,bool contiguous,unsigned budget) {
        assert(n==4096 && bits==36 && contiguous && budget==4096);
        return failVm();
    }
    void *mapping(){return dmaWord;}
    bool writeCombined(){return false;}
    int acquireDeviceWrites(unsigned off,unsigned n) {
        assert(off==0 && n==4096 && unmaps==1 && active==1);
        ++acquires;
        return failVm();
    }
    int release(){assert(acquires==1 && destroys==1); ++frees;return failVm();}
};
struct Vm {
    uint64_t ttbr;
    uint64_t ttbr0(){return ttbr;}
    int map(NativeAdrenoMemory *,unsigned,uint64_t va,unsigned rw,unsigned cache,unsigned attr,uint64_t *handle) {
        assert(va==GpuClientVaStart && rw==3 && cache==0 && attr==2);
        *handle=7;
        return failVm();
    }
    int unmap(uint64_t handle) {
        assert(handle==7 && active==1 && idles==2);
        ++unmaps;
        return failVm();
    }
};
struct NativeAdrenoProcessVm {Vm table{2};Vm *vm(){return &table;}};
static NativeAdrenoProcessVm client;
struct NativeAdrenoGpuContext {
    unsigned output_bits=36;
    Vm table{1};
    Vm *vm(){return &table;}
    int enableSwitching(){return failVm();}
    int createVm(NativeAdrenoProcessVm **out){*out=&client;return failVm();}
    int readTtbr0(uint64_t *value) {
        *value=active;
        if (vmFault==100 && idles==2) *value=2;
        return failVm();
    }
    int writeTtbr0(uint64_t value){if(failVm())return 1;active=value;return 0;}
    int destroyVm(NativeAdrenoProcessVm *p) {
        assert(active==1 && acquires==1 && p==&client);++destroys;return failVm();
    }
} gContext;
static NativeAdrenoGpuContext *NativeAdrenoGpuContextObject(){return &gContext;}

struct FakeRing {
    int restart(unsigned completed){assert(completed==71);return cpFault==9;}
    int attach(const NativeAdrenoRingIo *io,const NativeAdrenoRingCache *cache,void *r,unsigned rb,unsigned rv,
               void *m,unsigned mb,unsigned mv) {
        assert(io->poll==nubFenceStatus && cache->acq==ringAcquire && cache->pub==ringPublish);
        assert(r==backing[1] && rb==32768 && rv==0x200000 && m==backing[2] && mb==4096 && mv==0x300000);
        return cpFault==9;
    }
    int idle(const NativeAdrenoRingClock *,unsigned timeout){assert(timeout==20000);++idles;return failVm();}
    int submit(uint32_t *cmd,unsigned count,uint32_t *issued) {
        assert(active==2 && count==4 && cmd[0]==0x3d && cmd[1]==0 && cmd[2]==1);
        if(vmFault!=101) dmaWord[0]=cmd[3];
        *issued=8;
        return failVm();
    }
    int wait(uint32_t issued,const NativeAdrenoRingClock *,unsigned timeout,uint32_t *observed) {
        assert(timeout==20000 && issued==8 && active==2);
        *observed=vmFault==102?7:issued;
        return failVm();
    }
    unsigned completedFence(){return vmFault==103?7:8;}
} gRing;
struct NativeAdrenoCpInit {
    int run(const NativeAdrenoRingIo *,FakeRing *,const NativeAdrenoCpInitConfig *cfg,uint32_t *,bool fenced) {
        assert(!fenced && cfg->valid && cfg->sqe==0x100000 && cfg->pwrup==0x301000);
        assert(mmio[TB_CP_CP_SQE_INSTR_BASE]==cfg->sqe && !mmio[TB_CP_CP_SQE_INSTR_BASE+1]);
        ++cpStarts;
        mmio[TB_CP_CP_RB_RPTR]=10;
        mmio[TB_CP_CP_RB_WPTR]=cpFault==10?9:10;
        return cpFault==11;
    }
};
#include "cp.inc"
static void hostBarrier(unsigned) {std::atomic_thread_fence(std::memory_order_seq_cst);}
#include "vm.inc"

static int cp(unsigned fault=0,unsigned fail=0,bool hot=false) {
    cpFault=fault;failAt=fail;
    operations=elapsed=cpStarts=progressCalls=0;
    memset(mmio,0,sizeof(mmio));
    gCpu[3]=reinterpret_cast<volatile uint8_t *>(backing[3]);
    gBuffers[3]=kGpuKernelExtents[3];
    int status=initializeCp(hot,hot?71:0);
    assert(!hot || !progressCalls);
    if (!status)assert(cpStarts==1 && mmio[TB_CP_RBBM_INT_0_MASK]==TB_CP_A750_GPU_IRQ_MASK);
    return status;
}
static int probe(unsigned fault) {
    active=1;
    vmFault=fault;
    gProbeVm=nullptr;
    cpFault=vmOps=unmaps=frees=acquires=destroys=idles=0;
    int status=stageClientVmCheck();
    if (!status)assert(frees==1 && destroys==1 && active==1 && !gProbeVm);
    if (active!=1)assert(!unmaps && !frees && !destroys);
    if (fault==100 || fault==102 || fault==103)assert(!unmaps && !frees && !destroys);
    if (fault==101)assert(!frees && !destroys);
    return status;
}
static void race() {
    TbResident gate;
    assert(!gate.enter(1) && !gate.reserve(0,1) && !gate.reserve(1,7));
    for(unsigned stage:{1,4,5,7,8,9}) {
        std::atomic<unsigned> count{0},ready{0};
        std::vector<std::thread> workers;
        for(unsigned i=1;i<=12;++i) workers.emplace_back([&,i]{
            ++ready;
            while(ready.load()!=12) std::this_thread::yield();
            if (!gate.reserve(i,stage))return;
            ++count;
            assert(!gate.enter(i+1) && gate.enter(i) && !gate.enter(i));
            gate.reached=stage;
            gate.finish(true);
            assert(gate.release());
        });
        for(auto &t:workers)t.join();
        assert(count==1 && gate.reached==stage && !gate.reserve(1,stage));
    }
}
namespace lifecycle {
static unsigned calls, fail, verified;
static TbResident resident;
static bool step(){return ++calls!=fail;}
static bool nx_tb_probe(){return step();}
static void tb710fu_a750_prepare_firmware(){verified=step();}
static bool nx_tb_power(){return step();}
static bool nx_tb_smmu(){return step();}
static bool nx_tb_firmware(){return step();}
static bool nx_tb_gx(){return step();}
static int stageGpuDma(){return !step();}
static int initializeCp(bool,unsigned){return !step();}
static bool stageZap(){return step();}
static bool nx_tb_verified(){return step();}
static int stageClientVmCheck(){return !step();}
static int stagePublishGraphics(){return !step();}
static void nx_tb_live(){++calls;}
#include "run.inc"
static unsigned lifecycle(unsigned failure) {
    calls=verified=0;
    fail=failure;
    resident=TbResident{};
    for(unsigned target:{1,4,5,7,8,9}) {
        assert(resident.reserve(1,target) && resident.enter(1));
        const bool ok=runToTarget();
        resident.finish(ok);
        if(!ok) {
            assert(!resident.release() && !resident.reserve(1,target));
            assert(calls==failure);
            return calls;
        }
        assert(resident.release());
    }
    assert(!failure && resident.reached==9);
    return calls;
}
}
int main() {
    assert(!cp());
    const unsigned n=operations;
    for(unsigned i=1;i<=n;++i)assert(cp(0,i));
    for(unsigned i=1;i<=11;++i) {
        assert(cp(i));
        if(i==10)assert(elapsed==20000);
    }
    assert(!cp(0,0,true));
    assert(cp(9,0,true));
    assert(!probe(0));
    const unsigned m=vmOps;
    for(unsigned i=1;i<=m;++i)assert(probe(i));
    for(unsigned i=100;i<=103;++i)assert(probe(i));
    const unsigned steps=lifecycle::lifecycle(0);
    for(unsigned i=1;i<steps;++i)lifecycle::lifecycle(i);
    for(unsigned i=0;i<8;++i)race();
    printf("PASS %u injected CP access errors, 11 CP fault modes, hot restart, %u VM failures, %u lifecycle failures and 48 twelve-thread races\n",n,m+4,steps-1);
}
