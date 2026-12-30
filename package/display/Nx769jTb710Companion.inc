// SPDX-License-Identifier: BSD-2-Clause-Patent
// Adapted from limingerf/UniXNU-tb710fu bf0838d06cd6aa7c33d939f428a0bd99aa9b775c
// package/GopDisplaySupport.cpp, Q8. Preserve boot-lifetime WC descriptors.
// NX has fixed anchor pages. No lookup by a client-supplied physical address.
#include "Nx769jTb710Pair.h"
extern "C" void nx769j_display_dpu_start(void);
extern "C" uint32_t nx769j_display_dpu_map(unsigned,const uint64_t *,unsigned);
extern "C" bool nx769j_display_dpu_live(unsigned);
extern "C" volatile uint32_t nx769j_display_dpu_state;
extern "C" bool nx769j_tb710_seal(uint64_t,unsigned,uint32_t,uint32_t,bool);
extern "C" unsigned native_legacy_refresh_hz(void);
extern "C" bool nx769j_is_current_presenter(void);
namespace nx_tb {
struct Allocation {
    IOBufferMemoryDescriptor *desc;
    IOMemoryMap *view;
    uint64_t pages[dpu::kPages];
    uint64_t user;
};
static Allocation memory[3];
static TbDpuUbwcSlot slots[3];
static nx769j_cp::Slots retired;
static unsigned readyMask,reason,mode,grants,sealed,canceled,failures,errors,linearFlips,ubwcFlips;
static uint64_t writing,accepted,leaseAt,elapsedUs;
static uint32_t owner;
static bool mapped() {
    return (__atomic_load_n(&nx769j_display_dpu_state,__ATOMIC_ACQUIRE)&(1u<<31))!=0;
}
static bool live(unsigned slot) {
    return slot<3 && mapped() && nx769j_display_dpu_live(4+slot);
}
static void disable(unsigned why) {
    unsigned zero=0;
    if (__atomic_compare_exchange_n(&reason,&zero,why,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))
        IOLog("NX769J UBWC stop=%u\n",why);
}
static int find(uint64_t pa) {
    const unsigned mask=__atomic_load_n(&readyMask,__ATOMIC_ACQUIRE);
    for (unsigned i=0;i<3;++i) if ((mask&(1u<<i)) && slots[i].compFirstPa==pa) return int(i);
    return -1;
}
static bool active(unsigned slot,uint64_t seq) {
    return slot<3 && seq && __atomic_load_n(&owner,__ATOMIC_ACQUIRE)==slot+1 &&
        __atomic_load_n(&askedSlot,__ATOMIC_ACQUIRE)==slot+1 &&
        __atomic_load_n(&reservedSlot,__ATOMIC_ACQUIRE)==slot+1 &&
        __atomic_load_n(&issuedSequence,__ATOMIC_ACQUIRE)==seq &&
        __atomic_load_n(&writing,__ATOMIC_ACQUIRE)==seq;
}
static void init(unsigned selected) {
    if (selected!=1 || nx769j_dpu_pipe_mask()!=3 || native_legacy_refresh_hz()!=120) return;
    nx769j_display_dpu_start();
    if (!mapped()) { disable(1);return; }
    __atomic_store_n(&mode,selected,__ATOMIC_RELEASE);
    IOLog("NX769J UBWC ready mode=%u bytes=%u slots=4..6\n",selected,dpu::kTotalBytes);
}
// The admission CAS excludes a competing mapper or completion. No GPU lock
// or framebuffer lock is held across allocation, mapping or SMMU sync.
static bool prepare(unsigned slot,task_t task) {
    auto &a=memory[slot];
    if (__atomic_load_n(&readyMask,__ATOMIC_ACQUIRE)&(1u<<slot))
        return a.user && a.view && nx769j_display_dpu_live(4+slot);
    const IOOptionBits flags=IOOptionBits(kIODirectionInOut)|IOOptionBits(kIOMemoryMapperNone)|
        IOOptionBits(kIOMemoryKernelUserShared)|IOOptionBits(kIOMapWriteCombineCache);
    auto *desc=IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,flags,dpu::kTotalBytes,4096);
    if (!desc) return false;
    auto *ptr=desc->getBytesNoCopy();
    if (!ptr || desc->getLength()!=dpu::kTotalBytes || (uintptr_t(ptr)&4095)) {
        desc->release();return false;
    }
    bzero(ptr,dpu::kTotalBytes);
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
    for (unsigned i=0;i<dpu::kPages;++i) {
        IOByteCount length=0;
        a.pages[i]=desc->getPhysicalSegment(i*4096u,&length,kIOMemoryMapperNone);
        if (length<4096) {desc->release();return false;}
    }
    if (!dpu::validPages(a.pages,dpu::kPages)) {desc->release();return false;}
    auto *view=desc->createMappingInTask(task,0,kIOMapAnywhere|kIOMapWriteCombineCache);
    if (!view || !view->getVirtualAddress() || (view->getVirtualAddress()&4095) ||
        view->getLength()!=dpu::kTotalBytes || view->getPhysicalAddress()!=a.pages[0]) {
        if (view) view->release();
        desc->release();return false;
    }
    // Even a failed sync may have exposed an entry to a walker. Keep the
    // backing alive in that case and never reassign this IOVA during boot.
    a.desc=desc;
    a.view=view;
    a.user=view->getVirtualAddress();
    const uint32_t iova=nx769j_display_dpu_map(4u+slot,a.pages,dpu::kPages);
    if (!slots[slot].pair(slot,slotBase+slot*slotStep,a.pages,dpu::kPages,iova) ||
        !nx769j_display_dpu_live(4+slot)) return false;
    __atomic_fetch_or(&readyMask,1u<<slot,__ATOMIC_RELEASE);
    IOLog("NX769J UBWC pair=%u pages=%u pitch=%u flags=%u\n",slot,dpu::kPages,dpu::kPixelPitch,dpu::kFlagPitch);
    return true;
}
static bool owns(unsigned slot,uint64_t seq) {
    return slot<3 && seq && !nxGopOwner.closed() && nx769j_is_current_presenter() &&
        !__atomic_load_n(&directOff,__ATOMIC_ACQUIRE) &&
        __atomic_load_n(&askedSlot,__ATOMIC_ACQUIRE)==slot+1 &&
        __atomic_load_n(&reservedSlot,__ATOMIC_ACQUIRE)==slot+1 &&
        __atomic_load_n(&issuedSequence,__ATOMIC_ACQUIRE)==seq &&
        __atomic_load_n(&nxRetiredSequence,__ATOMIC_ACQUIRE)==seq &&
        __atomic_load_n(&gcTimedSequence,__ATOMIC_ACQUIRE)==seq;
}
static IOReturn acquire(task_t task,Request r,void *out) {
    if (r.magic!=kLease || !owns(r.slot,r.sequence)) return kIOReturnBadArgument;
    if (!__atomic_load_n(&mode,__ATOMIC_ACQUIRE) || __atomic_load_n(&reason,__ATOMIC_ACQUIRE) ||
        !mapped() || r.sequence<16 || native_legacy_refresh_hz()!=120 || nx769j_dpu_pipe_mask()!=3)
        return kIOReturnNotReady;
    if (__atomic_load_n(&writing,__ATOMIC_ACQUIRE) || __atomic_load_n(&accepted,__ATOMIC_ACQUIRE)==r.sequence)
        return kIOReturnBusy;
    const uint32_t ticket=__atomic_load_n(&nxRetiredTicket,__ATOMIC_RELAXED);
    if (!ticket || !gcCp.get(r.sequence,proc_selfpid(),ticket)) return kIOReturnNotReady;
    if (!prepare(r.slot,task) || !owns(r.slot,r.sequence)) {disable(2);return kIOReturnNotReady;}
    auto &s=slots[r.slot];
    s.begin(r.sequence,ticket);
    const MappingReply m{memory[r.slot].user,s.totalBytes,r.slot,kLease,s.pixelOffset,s.pixelPitch,s.flagPitch,0};
    memcpy(out,&m,sizeof(m));
    leaseAt=mach_absolute_time();
    __atomic_store_n(&owner,r.slot+1,__ATOMIC_RELEASE);
    __atomic_store_n(&writing,r.sequence,__ATOMIC_RELEASE);
    __atomic_add_fetch(&grants,1u,__ATOMIC_RELAXED);
    return kIOReturnSuccess;
}
static IOReturn finish(Receipt r,void *out) {
    if ((r.magic!=kSeal && r.magic!=kCancel) || !owns(r.slot,r.sequence) ||
        !active(r.slot,r.sequence) || !nx769j_tb710_seal(r.sequence,r.slot,r.linear,r.compressed,r.magic==kSeal)) {
        __atomic_add_fetch(&failures,1u,__ATOMIC_RELAXED);
        return kIOReturnNotReady;
    }
    if (r.magic==kSeal) {
        uint64_t ns=0;
        absolutetime_to_nanoseconds(mach_absolute_time()-leaseAt,&ns);
        elapsedUs+=ns/1000;
        const unsigned n=__atomic_add_fetch(&sealed,1u,__ATOMIC_RELAXED);
        if (n<=6 || !(n%120))
            IOLog("NX769J UBWC seq=%llu slot=%u linear=%u compressed=%u match=%u extra_us=%llu\n",
                  r.sequence,r.slot,r.linear,r.compressed,n,ns/1000);
        // Keep the current qualified frame. Stop admitting more work when
        // the extra conversion and readback alone cost a whole panel period.
        if (n==6 && elapsedUs>=50000) disable(3);
    } else {
        __atomic_add_fetch(&canceled,1u,__ATOMIC_RELAXED);
        disable(4);
    }
    memcpy(out,&r.sequence,sizeof(r.sequence));
    return kIOReturnSuccess;
}
static IOReturn call(task_t task,const void *in,size_t size,void *out) {
    unsigned idle=0;
    if (!__atomic_compare_exchange_n(&slotBusy,&idle,1u,false,__ATOMIC_ACQUIRE,__ATOMIC_RELAXED))
        return kIOReturnBusy;
    IOReturn result;
    if (size==sizeof(Request)) {
        Request r{};memcpy(&r,in,sizeof(r));
        result=acquire(task,r,out);
    } else {
        Receipt r{};memcpy(&r,in,sizeof(r));
        result=finish(r,out);
    }
    __atomic_store_n(&slotBusy,0u,__ATOMIC_RELEASE);
    return result;
}
static bool accept(uint64_t seq,unsigned key,bool tagged) {
    if (__atomic_load_n(&writing,__ATOMIC_ACQUIRE)) return false;
    if (!tagged) return true;
    return key && key<=3 && seq && __atomic_load_n(&accepted,__ATOMIC_ACQUIRE)==seq &&
        slots[key-1].sequence==seq && slots[key-1].published;
}
static bool take(unsigned slot,dpu::Surface &surface) {
    const uint64_t seq=__atomic_load_n(&accepted,__ATOMIC_ACQUIRE);
    return slot<3 && seq && __atomic_load_n(&nxRetiredSequence,__ATOMIC_ACQUIRE)==seq &&
        __atomic_load_n(&completedSlot,__ATOMIC_ACQUIRE)==slot+1 && mapped() &&
        slots[slot].get(seq,surface) && nx769j_display_dpu_live(4u+slot);
}
static void flip(bool compressed,unsigned slot,uint32_t err,unsigned confirmed) {
    unsigned &counter=compressed ? ubwcFlips : linearFlips;
    const unsigned n=__atomic_add_fetch(&counter,1u,__ATOMIC_RELAXED);
    if (err) __atomic_fetch_or(&errors,err,__ATOMIC_RELAXED);
    if ((compressed && (n<=9 || !(n%60))) || (err && n<=3))
        IOLog("NX769J UBWC latch=%u slot=%u compressed=%u count=%u err=%x\n",
              confirmed,slot,unsigned(compressed),n,err);
}
static void report() {
    if (!__atomic_load_n(&mode,__ATOMIC_ACQUIRE) && !__atomic_load_n(&reason,__ATOMIC_ACQUIRE)) return;
    auto load=[](unsigned &v){return __atomic_load_n(&v,__ATOMIC_RELAXED);};
    IOLog("NX769J UBWC slots=%x grants=%u sealed=%u canceled=%u failed=%u flips=%u linear=%u err=%x stop=%u\n",
          load(readyMask),load(grants),load(sealed),load(canceled),load(failures),load(ubwcFlips),
          load(linearFlips),load(errors),load(reason));
}
} // namespace nx_tb

extern "C" int nx769j_tb710_slot(uint64_t pa) {return nx_tb::find(pa);}
extern "C" bool nx769j_tb710_read(uint64_t pa) {
    const uint64_t seq=__atomic_load_n(&nx_tb::writing,__ATOMIC_ACQUIRE);
    const unsigned slot=__atomic_load_n(&nx_tb::owner,__ATOMIC_ACQUIRE)-1;
    return nx_tb::active(slot,seq) && pa==nx_tb::slots[slot].linearFirstPa;
}
extern "C" const uint64_t *nx769j_tb710_pages(uint64_t pa) {
    const int slot=nx_tb::find(pa);
    const uint64_t seq=__atomic_load_n(&nx_tb::writing,__ATOMIC_ACQUIRE);
    return slot>=0 && nx_tb::active(unsigned(slot),seq) ? nx_tb::memory[slot].pages : nullptr;
}
extern "C" bool nx769j_tb710_metadata(uint64_t pa,const uint32_t *m) {
    using namespace nx769j_tb710_dpu;
    return m && nx769j_tb710_pages(pa) && m[0]==kPixelOffset && m[1]==kPixelPitch &&
        m[2]==kFlagPitch && m[3]==kTotalBytes;
}
extern "C" void tb710fu_dpu_ubwc_note_gpu_write(uint64_t pa,uint32_t fence,uint32_t ring,
                                                uint64_t mid,uint64_t last,uint64_t bytes) {
    const int slot=nx_tb::find(pa);
    if (slot>=0 && nx769j_tb710_pages(pa)) nx_tb::slots[slot].note(pa,fence,ring,mid,last,bytes);
}
extern "C" bool nx769j_tb710_commit_locked(uint64_t seq,unsigned slot,uint32_t linear,uint32_t ticket,
                                           uint32_t prefix,bool publish) {
    if (!nx_tb::active(slot,seq) || !nx_tb::owns(slot,seq) ||
        !nx_tb::slots[slot].tryMarkWritten(seq,linear,ticket,prefix,
            nx_tb::retired.get(seq,proc_selfpid(),ticket)!=0,publish))return false;
    __atomic_store_n(&nx_tb::accepted,publish?seq:0,__ATOMIC_RELEASE);
    __atomic_store_n(&nx_tb::writing,0ull,__ATOMIC_RELEASE);
    return true;
}
