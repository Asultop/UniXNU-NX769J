// SPDX-License-Identifier: BSD-2-Clause-Patent
// Only the registered backboardd task receives a per-swap slot address.
// The boot page is never part of this handoff.
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IODeviceMemory.h>
#include "Nx769jCpTiming.h"
#include "Nx769jPixelProof.h"
#define native_gop_handoff_call nx769j_gop_dispatch
#define native_gop_handoff_memory nx769j_unused_boot_memory
#include <NativeGOPPresenter.cpp>
#undef native_gop_handoff_call
#undef native_gop_handoff_memory

extern "C" void proc_selfname(char *,int);
extern "C" unsigned nx769j_dpu_pipe_mask(void);
// Global counters, so the deltas include any concurrent clients. Keep these
// separate from the worker's own command buffer timestamps.
extern "C" volatile uint64_t native_adreno_cache_stats[5];
extern "C" volatile uint64_t native_adreno_maint_phase[8][2];
extern "C" volatile uint32_t native_adreno_submit_ibs[4];
extern "C" volatile uint64_t nx769j_gpu_access_stats[10];
namespace {
constexpr unsigned frameBytes=4464u*2480u;
constexpr unsigned allocation=(frameBytes+4095u)&~4095u;
struct Mapping {uint64_t address,bytes;};
static_assert(sizeof(Mapping)==16);
// One successful framebuffer client owns the conversion path for the boot.
// If it goes away, retain the mappings until teardown and use CPU fallback.
task_t compositor;
int32_t presenterPid;
IOBufferMemoryDescriptor *target;
IOMemoryMap *targetView;
unsigned preparing,failed,ready,completed;
unsigned phaseCount,clipped;
uint64_t encodeUs,submitUs;
struct GpuStamp { uint64_t sequence; uint32_t gpuUs,valid; };
static_assert(sizeof(GpuStamp)==16);
uint64_t gcSequence,gcTimedSequence,gcBegin,gcCache,gcSubmit,gcAcquire;
nx769j_cp::Slots gcCp;
uint32_t gcJobs;
uint64_t gcWallUs,gcCacheUs,gcSubmitKiB,gcAcquireKiB,gcGpuUs,gcCalls;
unsigned gcCounter,gcStampStatus[5];

struct SlotMapping {uint64_t address,bytes;uint32_t slot,reserved;};
static_assert(sizeof(SlotMapping)==24 && allocation==11071488);
constexpr uint64_t slotBase=0xe43d0000,slotStep=0xa90000;
static_assert(slotBase+2*slotStep+allocation<=0xe6440000);
IOMemoryMap *views[3];
uint64_t slotVA[3],issuedSequence;
unsigned reservedSlot,askedSlot,completedSlot,directOff,slotBusy;
// Each word is a sequence and a digest. Never carry a client pointer or
// trust a user-mode report as a reason to flip or release a slot.
uint64_t pendingDigest[3], postedDigest[3];

IOReturn leaseSlot(task_t task,uint64_t seq,void *out) {
    if(!seq || __atomic_load_n(&issuedSequence,__ATOMIC_ACQUIRE)!=seq)return kIOReturnNotReady;
    const unsigned key=__atomic_load_n(&reservedSlot,__ATOMIC_ACQUIRE);
    if(!key || key>3 || __atomic_load_n(&directOff,__ATOMIC_ACQUIRE))return kIOReturnNotReady;
    if(__atomic_exchange_n(&slotBusy,1u,__ATOMIC_ACQ_REL))return kIOReturnBusy;
    const unsigned slot=key-1;
    const uint64_t pa=slotBase+slot*slotStep;
    IOReturn rc=kIOReturnNotReady;
    if(!views[slot]) {
        auto *mem=IODeviceMemory::withRange(pa,allocation);
        auto *view=mem?mem->createMappingInTask(task,0,kIOMapAnywhere|kIOMapWriteCombineCache):nullptr;
        if(mem)mem->release();
        if(view && view->getPhysicalAddress()==pa && view->getLength()==allocation &&
           view->getVirtualAddress() && !(view->getVirtualAddress()&4095u)) {
            views[slot]=view;
            __atomic_store_n(&slotVA[slot],uint64_t(view->getVirtualAddress()),__ATOMIC_RELEASE);
            IOLog("NX769J DIRECT mapped slot=%u bytes=%u\n",slot,allocation);
        } else {
            if(view)view->release();
            __atomic_store_n(&directOff,1u,__ATOMIC_RELEASE);
            IOLog("NX769J DIRECT map failed slot=%u\n",slot);
        }
    }
    if(views[slot] && __atomic_load_n(&issuedSequence,__ATOMIC_ACQUIRE)==seq &&
       __atomic_load_n(&reservedSlot,__ATOMIC_ACQUIRE)==key) {
        const SlotMapping reply={__atomic_load_n(&slotVA[slot],__ATOMIC_ACQUIRE),allocation,slot,0};
        memcpy(out,&reply,sizeof(reply));
        __atomic_store_n(&askedSlot,key,__ATOMIC_RELEASE);
        rc=kIOReturnSuccess;
    }
    __atomic_store_n(&slotBusy,0u,__ATOMIC_RELEASE);
    return rc;
}

void beginCounters(uint64_t sequence) {
    __atomic_store_n(&gcBegin,mach_absolute_time(),__ATOMIC_RELAXED);
    __atomic_store_n(&gcCache,__atomic_load_n(&native_adreno_cache_stats[0],__ATOMIC_RELAXED),__ATOMIC_RELAXED);
    __atomic_store_n(&gcSubmit,__atomic_load_n(&native_adreno_maint_phase[3][1],__ATOMIC_RELAXED),__ATOMIC_RELAXED);
    __atomic_store_n(&gcAcquire,__atomic_load_n(&native_adreno_maint_phase[5][1],__ATOMIC_RELAXED),__ATOMIC_RELAXED);
    __atomic_store_n(&gcJobs,__atomic_load_n(&native_adreno_submit_ibs[0],__ATOMIC_RELAXED),__ATOMIC_RELAXED);
    __atomic_store_n(&gcSequence,sequence,__ATOMIC_RELEASE);
}
IOReturn endCounters(GpuStamp sample) {
    // Format 5 carries the last retired conversion fence. The elapsed
    // time must come from the kernel, never from a host wall clock.
    if(sample.valid==5) {
        sample.gpuUs=gcCp.get(sample.sequence,uint32_t(proc_selfpid()),sample.gpuUs);
        sample.valid=sample.gpuUs?1:4;
    }
    if(!sample.sequence || sample.valid>4 || (sample.valid!=1 && sample.gpuUs) ||
       (sample.valid==1 && (!sample.gpuUs || sample.gpuUs>10000000)))return kIOReturnBadArgument;
    uint64_t expected=sample.sequence;
    if(!__atomic_compare_exchange_n(&gcSequence,&expected,0,false,__ATOMIC_ACQ_REL,__ATOMIC_RELAXED))
        return kIOReturnBadArgument;
    const uint64_t ticks=mach_absolute_time()-__atomic_load_n(&gcBegin,__ATOMIC_RELAXED);
    const uint64_t maintenance=__atomic_load_n(&native_adreno_cache_stats[0],__ATOMIC_RELAXED)-
        __atomic_load_n(&gcCache,__ATOMIC_RELAXED);
    uint64_t ns=0;
    absolutetime_to_nanoseconds(ticks,&ns);
    __atomic_fetch_add(&gcWallUs,ns/1000,__ATOMIC_RELAXED);
    absolutetime_to_nanoseconds(maintenance,&ns);
    __atomic_fetch_add(&gcCacheUs,ns/1000,__ATOMIC_RELAXED);
    __atomic_fetch_add(&gcSubmitKiB,__atomic_load_n(&native_adreno_maint_phase[3][1],__ATOMIC_RELAXED)-
                       __atomic_load_n(&gcSubmit,__ATOMIC_RELAXED),__ATOMIC_RELAXED);
    __atomic_fetch_add(&gcAcquireKiB,__atomic_load_n(&native_adreno_maint_phase[5][1],__ATOMIC_RELAXED)-
                       __atomic_load_n(&gcAcquire,__ATOMIC_RELAXED),__ATOMIC_RELAXED);
    __atomic_fetch_add(&gcCalls,__atomic_load_n(&native_adreno_submit_ibs[0],__ATOMIC_RELAXED)-
                       __atomic_load_n(&gcJobs,__ATOMIC_RELAXED),__ATOMIC_RELAXED);
    __atomic_fetch_add(&gcGpuUs,sample.gpuUs,__ATOMIC_RELAXED);
    __atomic_fetch_add(&gcStampStatus[sample.valid],1u,__ATOMIC_RELAXED);
    __atomic_store_n(&gcTimedSequence,sample.sequence,__ATOMIC_RELEASE);
    const unsigned n=__atomic_add_fetch(&gcCounter,1u,__ATOMIC_RELAXED);
    if(n<=3 || !(n%16)) {
        auto get=[](uint64_t &value){return (unsigned long long)__atomic_load_n(&value,__ATOMIC_RELAXED);};
        auto count=[](unsigned i){return __atomic_load_n(&gcStampStatus[i],__ATOMIC_RELAXED);};
        auto a=[](unsigned i){return (unsigned long long)__atomic_load_n(&nx769j_gpu_access_stats[i],__ATOMIC_RELAXED);};
        IOLog("NX769J ACCESS n=%u scoped=%llu/%llu imports_kib=%llu/%llu owned_kib=%llu/%llu walked=%llu/%llu full=%llu/%llu\n",
              n,a(0),a(1),a(2),a(3),a(4),a(5),a(6),a(7),a(8),a(9));
        IOLog("NX769J GC perf n=%u wall_us=%llu gpu_us=%llu stamps=%u/%u/%u/%u/%u cache_us=%llu submit_kib=%llu acquire_kib=%llu jobs=%llu\n",
              n,get(gcWallUs),get(gcGpuUs),count(0),count(1),count(2),count(3),count(4),
              get(gcCacheUs),get(gcSubmitKiB),get(gcAcquireKiB),get(gcCalls));
    }
    return kIOReturnSuccess;
}
}

extern "C" void nx769j_cp_record(uint32_t pid,uint32_t fence,uint32_t latest,uint32_t status,
                                   uint64_t begin,uint64_t end) {
    gcCp.put(__atomic_load_n(&gcSequence,__ATOMIC_ACQUIRE),pid,fence,latest,status,begin,end);
}

extern "C" int32_t nx769j_presenter_pid(void) {
    return __atomic_load_n(&presenterPid,__ATOMIC_ACQUIRE);
}

extern "C" void nx769j_display_client_opened(void) {
    if(__atomic_load_n(&compositor,__ATOMIC_ACQUIRE))return;
    char name[32]={};
    proc_selfname(name,sizeof(name));
    if(strcmp(name,"backboardd"))return;
    task_t task=current_task(),none=nullptr;
    task_reference(task);
    if(!__atomic_compare_exchange_n(&compositor,&none,task,false,__ATOMIC_RELEASE,__ATOMIC_RELAXED))
        task_deallocate(task);
    else {
        __atomic_store_n(&presenterPid,proc_selfpid(),__ATOMIC_RELEASE);
        IOLog("NX769J GC compositor pid=%d\n",proc_selfpid());
    }
}

extern "C" IOMemoryDescriptor *native_gop_handoff_memory(void) { return nullptr; }
extern "C" bool nx769j_gc_lease_pa(void *task,uint64_t address,uint64_t bytes,uint64_t *pa);
extern "C" bool nx769j_gc_pa_active(uint64_t pa);
extern "C" bool nx769j_gc_reserve(unsigned slot);
extern "C" int nx769j_gc_release_slot(void);

extern "C" bool nx769j_gc_pa_active(uint64_t pa) {
    const unsigned key=__atomic_load_n(&askedSlot,__ATOMIC_ACQUIRE);
    return key && key<=3 && pa==slotBase+(key-1)*slotStep &&
           __atomic_load_n(&reservedSlot,__ATOMIC_ACQUIRE)==key &&
           __atomic_load_n(&issuedSequence,__ATOMIC_ACQUIRE)!=0;
}
extern "C" bool nx769j_gc_lease_pa(void *task,uint64_t address,uint64_t bytes,uint64_t *pa) {
    if(!task || task!=current_task() || task!=__atomic_load_n(&compositor,__ATOMIC_ACQUIRE) ||
       !pa || bytes!=allocation || !address)return false;
    const unsigned key=__atomic_load_n(&askedSlot,__ATOMIC_ACQUIRE);
    if(!key || key>3 || address!=__atomic_load_n(&slotVA[key-1],__ATOMIC_ACQUIRE))return false;
    const uint64_t base=slotBase+(key-1)*slotStep;
    if(!nx769j_gc_pa_active(base))return false;
    *pa=base;
    return true;
}
extern "C" void nx769j_check_pixels(unsigned slot,const volatile uint32_t *pixels,bool latched) {
    if(slot>=3 || !pixels)return;
    const uint64_t word=__atomic_exchange_n(latched?postedDigest+slot:pendingDigest+slot,
                                            0ull,__ATOMIC_ACQ_REL);
    if(!word)return;
    const uint32_t actual=nx769j_pixel::digest(pixels);
    IOLog("NX769J SCAN seq=%u slot=%u latched=%u hash=%x equal=%u\n",unsigned(word>>32),slot,
          unsigned(latched),actual,unsigned(actual==uint32_t(word)));
    if(!latched)__atomic_store_n(&postedDigest[slot],word,__ATOMIC_RELEASE);
}
extern "C" bool nx769j_gc_reserve(unsigned slot) {
    if(slot>=3 || __atomic_load_n(&directOff,__ATOMIC_ACQUIRE))return false;
    unsigned idle=0;
    if(!__atomic_compare_exchange_n(&reservedSlot,&idle,slot+1,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))return false;
    __atomic_store_n(&pendingDigest[slot],0ull,__ATOMIC_RELEASE);
    __atomic_store_n(&postedDigest[slot],0ull,__ATOMIC_RELEASE);
    return true;
}
extern "C" int nx769j_gc_release_slot(void) {
    __atomic_store_n(&issuedSequence,0ull,__ATOMIC_RELEASE);
    __atomic_store_n(&askedSlot,0u,__ATOMIC_RELEASE);
    const unsigned done=__atomic_exchange_n(&completedSlot,0u,__ATOMIC_ACQ_REL);
    const unsigned slot=__atomic_exchange_n(&reservedSlot,0u,__ATOMIC_ACQ_REL);
    return slot && done==slot ? int(slot-1) : -1;
}
extern "C" void nx769j_gc_disable(void) {
    __atomic_store_n(&failed,1u,__ATOMIC_RELEASE);
}
// The sampler never takes a driver lock or observes object addresses.
// Counters can advance independently while this snapshot is taken.
extern "C" void nx769j_gc_status(void) {
    auto read=[](unsigned &v){return __atomic_load_n(&v,__ATOMIC_ACQUIRE);};
    auto sequence=[](uint64_t &v){return (unsigned long long)__atomic_load_n(&v,__ATOMIC_ACQUIRE);};
    IOLog("NX769J LEASE issue=%llu timing=%llu reply=%u reserved=%u asked=%u done=%u fail=%u off=%u\n",
          sequence(issuedSequence),sequence(gcTimedSequence),read(completed),read(reservedSlot),
          read(askedSlot),read(completedSlot),read(failed),read(directOff));
}
extern "C" IOBufferMemoryDescriptor *nx769j_gc_target(void) {
    if(__atomic_load_n(&failed,__ATOMIC_ACQUIRE) || !__atomic_load_n(&ready,__ATOMIC_ACQUIRE))
        return nullptr;
    return target;
}

extern "C" IOReturn native_gop_handoff_call(uint32_t op,task_t task,const void *in,size_t inSize,
                                            void *out,size_t outSize) {
    if(!task || task!=current_task() || task!=__atomic_load_n(&compositor,__ATOMIC_ACQUIRE))
        return kIOReturnNotReady;
    if(nx769j_dpu_pipe_mask()!=3u || __atomic_load_n(&failed,__ATOMIC_ACQUIRE))return kIOReturnNotReady;
    if(op==NGP_METHOD_PRESENT) {
        // Process-wide emitter counters are diagnostic only. A report cannot
        // complete a swap, change its proof or extend a buffer lifetime.
        struct Passes { uint64_t seq; uint32_t counts[6]; };
        static_assert(sizeof(Passes)==32);
        if(in && inSize==sizeof(Passes) && !outSize) {
            Passes p{};
            memcpy(&p,in,sizeof(p));
            const unsigned key=__atomic_load_n(&reservedSlot,__ATOMIC_ACQUIRE);
            if(!key || key>3 || !p.seq || p.seq>UINT32_MAX ||
               p.seq!=__atomic_load_n(&issuedSequence,__ATOMIC_ACQUIRE) ||
               p.seq!=__atomic_load_n(&gcTimedSequence,__ATOMIC_ACQUIRE) ||
               p.seq!=(__atomic_load_n(&pendingDigest[key-1],__ATOMIC_ACQUIRE)>>32))
                return kIOReturnBadArgument;
            static uint64_t reported=0;
            if(__atomic_exchange_n(&reported,p.seq,__ATOMIC_ACQ_REL)==p.seq)return kIOReturnBusy;
            const auto &v=p.counts;
            IOLog("NX769J PASS seq=%u eligible=%u changed=%u draws=%u tiles=%u gmem=%u sysmem=%u\n",
                  unsigned(p.seq),v[0],v[1],v[2],v[3],v[4],v[5]);
            return kIOReturnSuccess;
        }
        if(in && inSize==sizeof(nx769j_pixel::Proof) && !outSize) {
            nx769j_pixel::Proof p{};
            memcpy(&p,in,sizeof(p));
            if(!p.valid(__atomic_load_n(&issuedSequence,__ATOMIC_ACQUIRE),
                        __atomic_load_n(&reservedSlot,__ATOMIC_ACQUIRE),
                        __atomic_load_n(&askedSlot,__ATOMIC_ACQUIRE),
                        __atomic_load_n(&gcTimedSequence,__ATOMIC_ACQUIRE)))return kIOReturnBadArgument;
            uint64_t empty=0;
            if(!__atomic_compare_exchange_n(&pendingDigest[p.slot],&empty,
                (p.sequence<<32)|p.dstHash,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))return kIOReturnBusy;
            IOLog("NX769J PIXEL seq=%u slot=%u samples=%u bad=%u x=%u y=%u src=%x dst=%x expect=%x\n",
                  unsigned(p.sequence),p.slot,p.samples,p.mismatches,p.firstX,p.firstY,
                  p.srcHash,p.dstHash,p.expectedHash);
            return kIOReturnSuccess;
        }
        if(in && inSize==sizeof(uint64_t) && out && outSize==sizeof(SlotMapping)) {
            uint64_t seq=0;
            memcpy(&seq,in,sizeof(seq));
            return leaseSlot(task,seq,out);
        }
        if(in && inSize==sizeof(GpuStamp) && !outSize) {
            GpuStamp stamp={};
            memcpy(&stamp,in,sizeof(stamp));
            return endCounters(stamp);
        }
        if(inSize || !out || outSize!=sizeof(Mapping))return kIOReturnBadArgument;
        NGPMode mode={};
        if(nx769j_gop_dispatch(NGP_METHOD_MODE,task,nullptr,0,&mode,sizeof(mode))!=kIOReturnSuccess ||
           mode.width!=1116 || mode.height!=2480 || mode.stride!=4464 || mode.bytes!=frameBytes)
            return kIOReturnNotReady;
        if(__atomic_exchange_n(&preparing,1u,__ATOMIC_ACQ_REL))return kIOReturnBusy;
        if(!target) {
            const IOOptionBits flags=static_cast<IOOptionBits>(kIODirectionInOut)|
                static_cast<IOOptionBits>(kIOMemoryMapperNone)|static_cast<IOOptionBits>(kIOMemoryKernelUserShared);
            target=IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,flags,allocation,4096);
            if(!target || !target->getBytesNoCopy()) {
                OSSafeReleaseNULL(target);
                __atomic_store_n(&preparing,0u,__ATOMIC_RELEASE);
                return kIOReturnNoMemory;
            }
            bzero(target->getBytesNoCopy(),allocation);
            targetView=target->createMappingInTask(task,0,kIOMapAnywhere);
            if(!targetView || !targetView->getVirtualAddress() ||
               (targetView->getVirtualAddress()&4095u) || targetView->getLength()!=allocation) {
                OSSafeReleaseNULL(targetView);
                OSSafeReleaseNULL(target);
                __atomic_store_n(&preparing,0u,__ATOMIC_RELEASE);
                return kIOReturnNoMemory;
            }
            IOLog("NX769J GC target bytes=%u pitch=4464\n",allocation);
        }
        Mapping result={targetView->getVirtualAddress(),allocation};
        memcpy(out,&result,sizeof(result));
        __atomic_store_n(&preparing,0u,__ATOMIC_RELEASE);
        return kIOReturnSuccess;
    }
    if(op==NGP_METHOD_WAIT_SWAP) {
        if(!__atomic_load_n(&preparing,__ATOMIC_ACQUIRE) && targetView &&
           !__atomic_exchange_n(&ready,1u,__ATOMIC_ACQ_REL))
            IOLog("NX769J GC worker ready pid=%d\n",proc_selfpid());
        if(!nx769j_gc_target())return kIOReturnNotReady;
    }
    NGPComplete q={};
    if(op==NGP_METHOD_COMPLETE_SWAP && in && inSize==sizeof(NGPComplete)) {
        memcpy(&q,in,sizeof(q));
        const unsigned key=__atomic_load_n(&askedSlot,__ATOMIC_ACQUIRE);
        if(q.status>=0x4e580100u && q.status<=0x4e580102u) {
            if(!q.sequence || q.sequence!=__atomic_load_n(&issuedSequence,__ATOMIC_ACQUIRE) ||
               key!=q.status-0x4e580100u+1 || key!=__atomic_load_n(&reservedSlot,__ATOMIC_ACQUIRE))
                return kIOReturnBadArgument;
            __atomic_store_n(&completedSlot,key,__ATOMIC_RELEASE);
            q.status=0;
            in=&q;
        } else if(key && q.sequence && q.sequence==__atomic_load_n(&issuedSequence,__ATOMIC_ACQUIRE)) {
            __atomic_store_n(&directOff,1u,__ATOMIC_RELEASE);
            IOLog("NX769J DIRECT fallback slot=%u status=%u\n",key-1,q.status);
        }
        if(q.status)IOLog("NX769J GC failure stage=%u sequence=%llu\n",q.status,(unsigned long long)q.sequence);
        if(!q.sequence && q.status) {nx769j_gc_disable();return kIOReturnSuccess;}
    }
    IOReturn result=nx769j_gop_dispatch(op,task,in,inSize,out,outSize);
    if(op==NGP_METHOD_WAIT_SWAP && !result && out && outSize==sizeof(NGPSwap)) {
        NGPSwap swap={};
        memcpy(&swap,out,sizeof(swap));
        __atomic_store_n(&issuedSequence,swap.sequence,__ATOMIC_RELEASE);
        beginCounters(swap.sequence);
    }
    if(op==NGP_METHOD_MODE)IOLog("NX769J GC mode status=0x%x\n",result);
    if(op==NGP_METHOD_COMPLETE_SWAP && !result && !q.status) {
        unsigned n=__atomic_add_fetch(&completed,1u,__ATOMIC_RELAXED);
        if(n<=3 || !(n%120))IOLog("NX769J GC replies=%u\n",n);
        if(q.reserved) {
            const unsigned encode=q.reserved&65535u,submit=q.reserved>>16;
            const unsigned unit=__atomic_load_n(&gcTimedSequence,__ATOMIC_ACQUIRE)==q.sequence?10u:1u;
            __atomic_fetch_add(&encodeUs,encode*unit,__ATOMIC_RELAXED);
            __atomic_fetch_add(&submitUs,submit*unit,__ATOMIC_RELAXED);
            __atomic_fetch_add(&clipped,unsigned(encode==65535u || submit==65535u),__ATOMIC_RELAXED);
            const unsigned count=__atomic_add_fetch(&phaseCount,1u,__ATOMIC_RELAXED);
            if(count<=3 || !(count%16))
                IOLog("NX769J GC timing n=%u encode_us=%llu submit_us=%llu clipped=%u\n",count,
                      (unsigned long long)__atomic_load_n(&encodeUs,__ATOMIC_RELAXED),
                      (unsigned long long)__atomic_load_n(&submitUs,__ATOMIC_RELAXED),
                      __atomic_load_n(&clipped,__ATOMIC_RELAXED));
        }
    }
    return result;
}
