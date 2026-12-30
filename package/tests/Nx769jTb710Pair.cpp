// SPDX-License-Identifier: BSD-2-Clause-Patent
// Compile the real handoff, including the generation, page and ticket checks.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <array>
#include "../display/Nx769jCpTiming.h"
#include "../display/Nx769jTb710Pair.h"
using namespace nx769j_tb710_dpu;
using IOByteCount=size_t;
using IOOptionBits=unsigned;
using IOReturn=int;
using task_t=void *;
enum { kIOReturnSuccess, kIOReturnNotReady, kIOReturnBadArgument, kIOReturnBusy,
       kIODirectionInOut=4,kIOMemoryMapperNone=8,kIOMemoryKernelUserShared=16,
       kIOMapWriteCombineCache=32,kIOMapAnywhere=64 };
template<class... Args> static void IOLog(const char *,Args...) {}
static uint64_t now=1,issuedSequence,gcTimedSequence,nxRetiredSequence;
static uint32_t nxRetiredTicket,askedSlot,reservedSlot,directOff,slotBusy,completedSlot;
static constexpr uint64_t slotBase=0xe43d0000,slotStep=0xa90000;
static void *kernel_task=&now;
static nx769j_cp::Slots gcCp;
static struct {bool closed() const {return false;}} nxGopOwner;
static unsigned which,mask=3,hz=120;
static bool good=true,context=true;
static uint64_t mach_absolute_time() {return now;}
static void absolutetime_to_nanoseconds(uint64_t t,uint64_t *ns){*ns=t;}
static int proc_selfpid() {return 42;}
static unsigned nx769j_dpu_pipe_mask(){return mask;}
extern "C" unsigned native_legacy_refresh_hz(){return hz;}
extern "C" bool nx769j_is_current_presenter(){return good;}
extern "C" {
volatile uint32_t nx769j_display_dpu_state=0;
void nx769j_display_dpu_start(){nx769j_display_dpu_state=1u<<31;}
bool nx769j_display_dpu_live(unsigned slot){return context && slot>=4 && slot<=6;}
uint32_t nx769j_display_dpu_map(unsigned slot,const uint64_t *p,unsigned n){
    assert(slot==which+4 && validPages(p,n));
    return iova(slot);
}
}
alignas(4096) static uint8_t data[3][kTotalBytes];
static uint64_t physical(unsigned slot){return 0x100000000ull+slot*0x4000000ull;}
struct IOMemoryMap {
    unsigned index;
    uint64_t getVirtualAddress()const{return uintptr_t(data[index]);}
    uint64_t getPhysicalAddress()const{return physical(index);}
    size_t getLength()const{return kTotalBytes;}
    void release(){assert(false);}
};
struct IOBufferMemoryDescriptor {
    unsigned index;
    static IOBufferMemoryDescriptor *inTaskWithOptions(void *task,unsigned opts,size_t len,size_t align){
        static IOBufferMemoryDescriptor desc[3]={{0},{1},{2}};
        assert(task==kernel_task && opts==60 && len==kTotalBytes && align==4096);
        return &desc[which];
    }
    void *getBytesNoCopy()const{return data[index];}
    size_t getLength()const{return kTotalBytes;}
    uint64_t getPhysicalSegment(size_t offset,size_t *len,unsigned opts)const{
        assert(opts==8);*len=4096;
        return physical(index)+2*offset;
    }
    IOMemoryMap *createMappingInTask(task_t,size_t,unsigned flags)const{
        static IOMemoryMap maps[3]={{0},{1},{2}};assert(flags==96);return &maps[index];
    }
    void release(){assert(false);}
};
#include "../display/Nx769jTb710Companion.inc"
static uint32_t prefix;
extern "C" bool nx769j_tb710_seal(uint64_t seq,unsigned slot,uint32_t l,uint32_t c,bool publish){
    assert(slotBusy);
    return nx769j_tb710_commit_locked(seq,slot,l,c,prefix,publish);
}
int main(){
    using namespace nx_tb;
    init(1);
    assert(mapped() && live(1) && !live(3));
    for(unsigned i=0;i<9;i++) {
        which=i%3;
        const uint64_t seq=16+i;
        const uint32_t linear=200+i*3, ticket=linear+1;
        askedSlot=reservedSlot=which+1;
        completedSlot=0;
        issuedSequence=gcTimedSequence=nxRetiredSequence=seq;
        nxRetiredTicket=linear;
        gcCp.put(seq,42,linear,linear,31,100,200);
        Request q{seq,kLease,which};MappingReply m{};
        auto get=[&](){return call(kernel_task,&q,sizeof q,&m);};
        good=false;assert(get()!=0);good=true;
        slotBusy=1;assert(get()==kIOReturnBusy);slotBusy=0;
        if (i==8) {assert(get()==kIOReturnNotReady);break;}
        assert(!get() && m.bytes==kTotalBytes && m.slot==which && m.address==uintptr_t(data[which]));
        assert(get()==kIOReturnBusy && !accept(seq,which+1,false));
        const uint64_t pa=physical(which);
        const auto *pages=nx769j_tb710_pages(pa);
        assert(pages && nx769j_tb710_read(slotBase+which*slotStep));
        uint32_t meta[4]={kPixelOffset,kPixelPitch,kFlagPitch,kTotalBytes};
        assert(nx769j_tb710_metadata(pa,meta));
        ++meta[2];assert(!nx769j_tb710_metadata(pa,meta));
        const bool cancel=i==7;
        Receipt r{seq,cancel?kCancel:kSeal,which,linear,cancel?0:ticket};
        uint64_t ack=0;
        auto seal=[&](){return call(kernel_task,&r,sizeof r,&ack);};
        prefix=linear;
        if (!cancel) {
            assert(seal() && !ack);
            tb710fu_dpu_ubwc_note_gpu_write(pa,ticket,0,pages[kPages/2],pages[kPages-1],kTotalBytes);
            retired.put(seq,42,ticket,ticket,31,200,300);
            assert(seal() && !ack);
            prefix=ticket;
            ++r.linear;assert(seal());--r.linear;
            retired.put(seq,43,ticket,ticket,31,200,300);
            assert(seal());
            retired.put(seq,42,ticket,ticket,31,200,300);
        }
        now+=1000;
        assert(!seal() && ack==seq && seal() && !nx769j_tb710_pages(pa));
        assert(accept(seq,which+1,true)==!cancel && !accept(seq-1,which+1,true));
        Surface surface{};
        assert(!take(which,surface));completedSlot=which+1;
        context=false;assert(!take(which,surface));context=true;
        assert(take(which,surface)==!cancel);
        if (!cancel) assert(valid(surface) && surface.iova==iova(which+4));
        flip(!cancel,which,0,i+1);
    }
    for (unsigned bit=0;bit<6;++bit) {
        auto s=slots[0];s.begin(123,5);
        s.note(s.compFirstPa,bit==0?4:6,bit==1,s.compMidPa+(bit==2),s.compLastPa+(bit==3),s.totalBytes+(bit==4));
        if(bit==5)s.note(s.compFirstPa,7,0,s.compMidPa,s.compLastPa,s.totalBytes);
        assert(!s.tryMarkWritten(123,5,6,8,true,true));
    }
    report();
    puts("PASS TB710 3 WC pairs, 2810 noncontiguous pages each, owner, dual retirement, stale, conflict, cancellation");
}
