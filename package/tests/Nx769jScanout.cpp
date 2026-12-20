// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise the production scanout methods with simulated DMA ownership.
#include <cassert>
#include <cstdint>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include "../usb/Nx769jScreenshot.h"
extern "C" void nx769j_shot_arm(void *) {}
static uint32_t tracing;
static unsigned profile;
static unsigned nx769j_hot_profile() { return profile; }
static char timeline[240];
static uint32_t nx769j_ui_trace_active() { return tracing; }
static void nx769j_check_pixels(unsigned,const volatile uint32_t *,bool) {}

using addr64_t = uintptr_t;
static void absolutetime_to_nanoseconds(uint64_t ticks,uint64_t *ns) { *ns=ticks*1000; }
using IOOptionBits = unsigned;
enum { kIODirectionInOut = 1, kIOMemoryMapperNone = 2, kIOMapAnywhere = 4,
       kIOMapReadOnly = 8, kIOMapCopybackCache = 16, kIOMapDefaultCache = 0,
       kIOMapWriteCombineCache = 32, kernel_task = 1 };
struct OriginalLegacySwapRequest {};
struct Page {
    unsigned completed = 0, released = 0, lastMapOptions = 0;
    unsigned bytes = 8960 * 2480;
    unsigned physical = 0;
    unsigned getPhysicalAddress() { return physical; }
    static Page *withRange(unsigned pa, unsigned size) {
        static Page pages[3];
        assert(pa > 0xe3940000 && uint64_t(pa)+size <= 0xe6440000);
        const unsigned n=(pa-0xe3940000)/size-1;
        assert(n<3);
        pages[n].physical=pa;
        pages[n].bytes=size;
        return &pages[n];
    }
    void complete() { ++completed; }
    void release() { ++released; }
    unsigned getLength() { return bytes; }
    void *getBytesNoCopy() { return this; }
    uintptr_t getVirtualAddress() { return reinterpret_cast<uintptr_t>(this); }
    Page *map(unsigned options) { lastMapOptions = options; return this; }
    static Page *inTaskWithOptions(int, unsigned, unsigned, unsigned) { return nullptr; }
};
using IOBufferMemoryDescriptor = Page;
using IODeviceMemory = Page;
using IOMemoryDescriptor = Page;
using IOMemoryMap = Page;
#define OSSafeReleaseNULL(p) do { if (p) (p)->release(); (p) = nullptr; } while (0)
struct Display {
    const OriginalLegacySwapRequest *validated[8]={};
    uint64_t nxHid[8]={};
    uint64_t validatedMachAt(const OriginalLegacySwapRequest *) const { return 0; }
    static constexpr unsigned kDirectSlots=3, kCtlFlush=0x16018, kVig[2]={0x5000,0x7000}, kBootStride=4464,
                              kBootIova=0xe3940000;
    struct DirectSlot { Page *memory, *surface; uint32_t iova; } directSlots[3]{};
    struct Pin { int slot=-1; bool isPinnedSlot(int i) const { return slot==i; }
        bool hasDeferredRetire()const{return false;}
    } snapshotPin;
    uint32_t regs[0x37000 / 4]{}, *mdp=regs;
    uint32_t nx769j_display_dpu_state=0x80000001;
    Page *mdpMap=nullptr;
    uint64_t *directPages=nullptr;
    int shownSlot=-1, pendingSlot=-1, stagedSlot=-1;
    unsigned unmaps=0, conversions=0, flips=0, flushes=0, fills=0, blanks=0;
    bool unmapOk=true, directBoot=true, shadowValid=true, transferred=false;
    const OriginalLegacySwapRequest *latchRequest=nullptr, *stagedRequest=nullptr;
    unsigned native_legacy_direct[4]{};
    void IOLog(const char *format, ...) {
        if(!std::strstr(format,"NX769J TL l "))return;
        va_list args;
        va_start(args,format);
        std::vsnprintf(timeline,sizeof(timeline),format,args);
        va_end(args);
    }
    uint64_t latchStart=0;
    bool nx769j_display_dpu_map(unsigned i, const uint64_t *pages, unsigned count) {
        assert(!pages && !count && directSlots[i].memory->completed==0);
        ++unmaps;
        return unmapOk;
    }
    int directSlot(Page *p, Page *) { return p==nxBuffers[0] ? 0 : p==nxBuffers[1] ? 1 : 2; }
    void IOFreeData(void *, unsigned) {}
    void flush_dcache64(addr64_t, unsigned, bool) { ++flushes; }
    bool convertHalfRows(void *dst, unsigned size, unsigned stride, const void *, unsigned src,
                         uint64_t pitch, unsigned w, unsigned h) {
        assert(dst!=directSlots[shownSlot].memory && size==4464*2480 && stride==4464);
        assert(w==1116 && h==2480 && pitch==8960 && src==8960*2479+8928);
        ++conversions;
        return true;
    }
    void flip(unsigned iova, unsigned stride) {
        assert(stride==4464 && flushes==(nxSplash?1:2)*conversions+fills);
        if(nxDirectFrames)assert(!conversions && !fills);
        else assert(conversions+fills==1);
        regs[(kVig[0]+0x14)/4]=iova;
        nxArmLatch();
        ++flips;
    }
    bool native_legacy_fill_pixels(void *dst,unsigned bytes,unsigned stride,unsigned w,unsigned h,unsigned pixel) {
        assert(dst==nxBuffers[1] && dst!=directSlots[shownSlot].memory && stride==4464 && bytes==stride*h);
        assert(w==1116 && h==2480 && pixel==0xff000000u);
        ++fills;
        return true;
    }
    void native_legacy_frame_observed(unsigned kind,int,int,int,int,int) {
        assert(kind==1 && transferred && flips==1);
        ++blanks;
    }
    uint64_t mach_absolute_time() { return 1; }
    void nx769j_bgra_copy_observed(uint64_t, uint64_t, const uint32_t *, uint64_t,
                                   uint64_t,uint64_t,uint64_t,uint32_t,uint32_t) {}
    bool native_legacy_copy_pixels(void *dst,unsigned size,unsigned stride,const void *,unsigned span,
                                   uint64_t pitch,unsigned w,unsigned h) {
        assert(dst && stride==4464 && size==4464*2480 && pitch==4480);
        assert(w==1116 && h==2480 && span==4480*2479+4464);
        ++conversions;
        return true;
    }
    void nx769j_half_staged(uint64_t, uint64_t, const uint32_t *) {}
    void noteScanTaken(const OriginalLegacySwapRequest *, Page *) {}
    void native_legacy_swap_stage(unsigned) {}
    void countFormat(unsigned) {}
    void stat(unsigned) {}
    void note(unsigned, int, const OriginalLegacySwapRequest *) {}
    void noteFlipDelay(const OriginalLegacySwapRequest *) {}
    void armLatchTimer(bool) { assert(latchRequest && transferred && (nxDirectFrames || pendingSlot==1)); }
    int reserved=-1;
    bool directOn=true,accept=true;
    const OriginalLegacySwapRequest *head=nullptr;
    const OriginalLegacySwapRequest *pendingSwapRequest() const {return head;}
    bool isValidated(const OriginalLegacySwapRequest *r) const {return r==head;}
    unsigned halfOfferFormat()const{return 3;}
    bool native_legacy_gpu_offer(Display *,Page *,uint64_t,unsigned,unsigned,unsigned){return accept;}
    bool nx769j_gc_reserve(unsigned i) {assert(reserved<0);reserved=int(i);return true;}
    int nx769j_gc_release_slot() {int i=reserved;reserved=-1;return i;}
    Page *nx769j_gc_target(){return nullptr;}
#include "../display/Nx769jScanout.inc"
#include "../display/Nx769jDirectTarget.inc"
};

int main() {
    Display d;
    d.nxPipeMask=1;
    Page front, back, source;
    OriginalLegacySwapRequest request;
    {
        Display direct;
        direct.nxSplash=true;
        direct.nxPipeMask=3;
        direct.head=&request;
        auto &l=direct.regs[(direct.kVig[0]+0x14)/4];
        auto &r=direct.regs[(direct.kVig[1]+0x14)/4];
        l=r=direct.kBootIova;
        for(int i=0;i<9;++i) {
            assert(direct.nxOfferFrame(&source,8960) && direct.reserved==i%3);
            assert(!direct.nxIdle(i%3) && !direct.nxOfferFrame(&source,8960));
            direct.nxFinishLease(0);
            assert(!direct.nxIdle(i%3));
            assert(direct.nxShowResult(&request) && direct.pendingSlot==i%3 && direct.flips==unsigned(i+1));
            assert(!direct.nxLeaseAvailable(i%3));
            r=l;
            assert(direct.nxLeaseAvailable((i+1)%3));
            direct.snapshotPin.slot=(i+1)%3;
            assert(!direct.nxLeaseAvailable((i+1)%3));
            direct.snapshotPin.slot=-1;
            direct.shownSlot=direct.pendingSlot;direct.pendingSlot=-1;direct.latchRequest=nullptr;
        }
        assert(direct.nxDirectFrames==9 && !direct.conversions && !direct.flushes);
        direct.accept=false;
        assert(!direct.nxOfferFrame(&source,8960) && direct.reserved==-1);
        direct.accept=true;
        assert(direct.nxOfferFrame(&source,8960));
        const int lost=direct.reserved;
        direct.nxFinishLease(1);
        assert(!direct.nxIdle(lost) && !direct.nxLeaseAvailable(lost) && direct.nxDelivered==-1);
        assert(direct.nxOfferFrame(&source,8960) && direct.reserved!=lost);
    }
    d.nxBuffers[0]=&front;
    d.nxBuffers[1]=&back;
    d.directSlots[0]={&front,&front,0x10000000};
    d.directSlots[1]={&back,&back,0x12000000};
    d.regs[(d.kVig[0]+0x14)/4]=0x10000000;
    assert(!d.nxReleaseSlot(0)); // hardware can still own a retired page
    d.shownSlot=0;
    d.snapshotPin.slot=1;
    assert(!d.nxPresentHalf(&request,&source,8960,1116,2480));
    d.snapshotPin.slot=-1;
    d.regs[d.kCtlFlush/4]=1;
    assert(!d.nxReleaseSlot(1));
    d.regs[d.kCtlFlush/4]=0;
    assert(!d.nxPresentHalf(&request,&source,4464,1116,2480));
    assert(d.nxPresentHalf(&request,&source,8960,1116,2480));
    assert(source.lastMapOptions == (kIOMapAnywhere | kIOMapReadOnly | kIOMapDefaultCache));
    assert((source.lastMapOptions & kIOMapCopybackCache) == 0);
    assert(d.flips==1 && d.pendingSlot==1 && d.shownSlot==0);
    assert(d.nxLatchPending(1,false) && d.nxLatchPending(1,true));
    assert(d.nxLatchPending(1,true) && d.native_legacy_direct[3]==1);
    d.regs[(d.kVig[0]+0x14)/4]=0x10000000;
    assert(d.nxLatchPending(0,true) && !d.nxConfirmed);
    d.regs[(d.kVig[0]+0x14)/4]=0x12000000;
    assert(d.nxLatchPending(0,true) && !d.nxConfirmed); // only the shadow address changed
    d.regs[d.nxIntfFrame/4]=1;
    assert(d.nxLatchPending(1,true));
    assert(!d.nxLatchPending(0,true) && d.nxConfirmed==1);
    assert(!d.nxPresentHalf(&request,&source,8960,1116,2480));
    assert(!d.nxReleaseSlot(0) && !d.nxReleaseSlot(1) && d.unmaps==0);
    d.latchRequest=nullptr;
    d.shownSlot=1;
    d.pendingSlot=-1;
    d.unmapOk=false;
    assert(!d.nxReleaseSlot(0));
    assert(!front.released && !front.completed);
    d.unmapOk=true;
    assert(d.nxReleaseSlot(0));
    assert(front.completed==1 && front.released==2 && !d.directSlots[0].memory);
    d.nxArmLatch();
    d.nxBootPending=true;
    assert(!d.nxBootLatched() && d.shownSlot==1);
    d.regs[(d.kVig[0]+0x14)/4]=d.kBootIova;
    d.regs[d.kCtlFlush/4]=1;
    assert(!d.nxBootLatched() && d.shownSlot==1 && !d.nxIdle(0));
    d.regs[d.kCtlFlush/4]=0;
    assert(!d.nxBootLatched() && !d.nxIdle(0));
    d.regs[d.nxIntfFrame/4]=2;
    assert(d.nxBootLatched() && d.shownSlot==-1 && d.directBoot);
    d.nx769j_display_dpu_state=0;
    assert(!d.nxIdle(0));

    Display blank;
    blank.nxPipeMask=1;
    blank.nxBuffers[0]=&front;
    blank.nxBuffers[1]=&back;
    blank.directSlots[0]={&front,&front,0x10000000};
    blank.directSlots[1]={&back,&back,0x12000000};
    blank.shownSlot=0;
    blank.regs[(blank.kVig[0]+0x14)/4]=0x10000000;
    blank.regs[blank.nxIntfFrame/4]=0xfffffffe;
    blank.snapshotPin.slot=1;
    assert(!blank.nxPresentBlank(&request,1116,2480) && !blank.fills);
    blank.snapshotPin.slot=-1;
    assert(!blank.nxPresentBlank(&request,1115,2480));
    assert(blank.nxPresentBlank(&request,1116,2480));
    assert(blank.blanks==1 && blank.fills==1 && blank.pendingSlot==1 && blank.flips==1);
    assert(!blank.nxPresentBlank(&request,1116,2480));
    assert(blank.nxLatchPending(0,false));
    assert(!blank.nxRetryUs(120));
    blank.regs[blank.nxIntfLine/4]=120;
    assert(blank.nxRetryUs(120)==3200 && blank.nxRetryUs(60)==3200 && !blank.nxRetryUs(0));
    blank.regs[blank.nxIntfLine/4]=2000;
    assert(blank.nxRetryUs(120)==1002 && blank.nxRetryUs(90)==1603);
    blank.regs[blank.nxIntfLine/4]=2552;
    assert(!blank.nxRetryUs(120));
    blank.regs[blank.nxIntfFrame/4]=UINT32_MAX;
    assert(blank.nxLatchPending(0,false));
    blank.regs[blank.nxIntfFrame/4]=0;
    assert(!blank.nxLatchPending(0,false)); // natural wrap
    blank.nxSubmitFrame=50;
    assert(!blank.nxFrameAdvanced(49) && !blank.nxFrameAdvanced(50) && blank.nxFrameAdvanced(51));

    for(unsigned mode=0;mode<4;++mode) {
        blank.regs[0x362b4/4]=(mode&1)?0x80000001u:0;
        blank.regs[0x36004/4]=(mode&2)?0x80000000u:0;
        const unsigned active=(mode?0x360a4:0x360ac)/4;
        const unsigned other=(mode?0x360ac:0x360a4)/4;
        blank.regs[active]=70;
        blank.regs[other]=300;
        blank.nxArmLatch();
        blank.regs[other]++;
        blank.regs[blank.nxIntfLine/4]=120;
        assert(blank.nxLatchPending(0,false) && blank.nxRetryUs(120)==3200);
        blank.regs[active]++;
        assert(blank.nxLatchPending(1,false) && !blank.nxRetryUs(120));
        assert(!blank.nxLatchPending(0,false));
    }
    // Auto refresh drops after FLUSH. The other counter is ahead but
    // cannot confirm that this page was latched until it advances again.
    blank.nxArmLatch();
    blank.regs[0x362b4/4]=blank.regs[0x36004/4]=0;
    assert(!blank.nxRetryUs(120) && blank.nxLatchPending(0,false));
    blank.regs[0x360ac/4]++;
    assert(!blank.nxLatchPending(0,false));
    blank.regs[0x36004/4]=UINT32_MAX;
    blank.nxArmLatch();
    blank.regs[0x36004/4]=0;
    assert(blank.nxLatchPending(0,false));
    blank.regs[0x360ac/4]++;
    assert(!blank.nxLatchPending(0,false));
    blank.regs[0x362b4/4]=0x80000001u;
    blank.regs[(blank.kVig[0]+0x14)/4]=blank.kBootIova;
    blank.nxBootPending=true;
    blank.nxArmLatch();
    blank.regs[0x360ac/4]++;
    assert(!blank.nxBootLatched());
    blank.regs[0x360a4/4]++;
    assert(blank.nxBootLatched());

    // A delayed observation of frame A must never wrap the scheduling
    // deadline forward to another beat. All proof still comes from MMIO.
    {
        Display pace;
        pace.nxPipeMask=3;
        pace.nxSplash=true;
        pace.nxSubmitSource=pace.nxMdpFrame;
        pace.nxSubmitFrame=100;
        assert(pace.nxPaceDelay(10,60)==200); // no anchor yet
        pace.nxRate.last=1000;
        pace.nxRate.source=pace.nxMdpFrame;
        pace.nxRate.frame=100;
        assert(pace.nxPaceDelay(1001,60)==1600);
        assert(pace.nxPaceDelay(1000+14500,60)==366);
        assert(pace.nxPaceDelay(1000+15100,60)==100);
        assert(pace.nxPaceDelay(1000+16680,60)==100);
        assert(pace.nxPaceDelay(1000+49999,60)==100);
        assert(pace.nxPaceDelay(1001,120)==1600);
        assert(pace.nxPaceDelay(1000+6200,120)==333);
        assert(pace.nxPaceDelay(1000+6600,120)==100);
        assert(pace.nxPaceDelay(1000+8340,120)==100);
        profile=2;
        assert(pace.nxPaceDelay(1000+6200,120)==285);
        assert(pace.nxPaceDelay(1000+6600,120)==60);
        assert(pace.nxPaceDelay(1000+15100,60)==100);
        profile=0;
        assert(!pace.nxPaceDelay(1001,90) && !pace.nxPaceDelay(1001,0));
        assert(pace.nxPaceDelay(999,60)==200);
        pace.nxSubmitFrame=101;
        assert(pace.nxPaceDelay(1000+18000,60)==1600);
        assert(pace.nxPaceDelay(1000+32500,60)==100);
        pace.nxSubmitFrame=107;
        assert(pace.nxPaceDelay(1000+18000,60)==200);
        pace.nxSubmitFrame=1;
        pace.nxRate.frame=UINT32_MAX-1;
        assert(pace.nxPaceDelay(1000+50000,60)==1600);
        pace.nxRate.source=pace.nxIntfFrame;
        assert(pace.nxPaceDelay(1001,60)==200);
        pace.nxSubmitSource=pace.nxIntfFrame;
        assert(!pace.nxPaceDelay(1001,60));
        assert(!pace.nxConfirmed && !pace.flips);
    }

    Display split;
    Page third;
    split.nxPipeMask=3;
    auto &left=split.regs[(split.kVig[0]+0x14)/4];
    auto &right=split.regs[(split.kVig[1]+0x14)/4];
    split.nxBuffers[0]=&front;
    split.nxBuffers[1]=&back;
    split.nxBuffers[2]=&third;
    split.directSlots[0]={&front,&front,0x10000000};
    split.directSlots[1]={&back,&back,0x12000000};
    split.directSlots[2]={&third,&third,0x14000000};
    left=right=split.kBootIova;
    int slot=-1;
    for(int i=0;i<6;++i) {
        assert(split.nxBackBuffer(4464*2480,slot)==split.nxBuffers[i%3] && slot==i%3);
        split.pendingSlot=slot;
        split.nxArmLatch();
        left=split.directSlots[slot].iova;
        split.regs[split.nxIntfFrame/4]++;
        assert(split.nxLatchPending(0,false) && !split.nxIdle((slot+1)%3));
        right=left;
        assert(split.nxLatchPending(2,false));
        assert(!split.nxLatchPending(0,false));
        split.shownSlot=slot;
        split.pendingSlot=-1;
    }
    assert(split.nxConfirmed==6);
    Display splash;
    splash.nxPipeMask=3;
    splash.nxSplash=true;
    splash.nx769j_display_dpu_state=0;
    splash.regs[(splash.kVig[0]+0x14)/4]=splash.kBootIova;
    splash.regs[(splash.kVig[1]+0x14)/4]=splash.kBootIova;
    for(int i=0;i<6;++i) {
        auto *page=splash.nxBackBuffer(4464*2480,slot);
        assert(page && slot==i%3 && splash.nxDestination(slot)==page);
        assert(page->physical==splash.kBootIova+splash.nxSpan*(slot+1));
        assert(page->lastMapOptions==(kIOMapAnywhere|kIOMapWriteCombineCache));
        splash.regs[(splash.kVig[0]+0x14)/4]=page->physical;
        splash.regs[(splash.kVig[1]+0x14)/4]=page->physical;
        splash.shownSlot=slot;
        assert(!splash.nxReleaseSlot(slot));
    }
    assert(splash.nxReleaseSlot(0) && !splash.unmaps);
    splash.nxNextPage=1;
    assert(!splash.nxPresentPixels(&request,&source,4463,1116,2480,false));
    assert(splash.nxPresentPixels(&request,&source,4480,1116,2480,false));
    assert(splash.pendingSlot==1 && splash.flips==1);
    assert(source.lastMapOptions==(kIOMapAnywhere|kIOMapReadOnly|kIOMapCopybackCache));
    Display rate;
    rate.nxSubmitSource=rate.nxMdpFrame;
    auto sample=[&](uint64_t end,uint32_t frame) {
        auto &r=rate.nxRate;
        r.begin=end-14000;
        r.ready=end-13000;
        r.copied=end-5000;
        r.posted=end-4000;
        r.half=true;
        rate.nxRateComplete(end,frame);
    };
    sample(20000,0xfffffffeu);
    rate.nxValidated=21000;
    rate.nxEntry=21200;
    rate.nxFenceDone=21400;
    rate.nxGpuDone=22400;
    rate.nxTouch=19900;
    assert(!timeline[0]);
    tracing=1;
    sample(36666,0);
    assert(!std::strcmp(timeline,"NX769J TL l n=1 frame=0 us=36666 fence=200 gpu=1000 copy=9000 swap=21000\n"));
    tracing=0;
    assert(rate.nxWait.n==1 && rate.nxWait.producer==1000 && rate.nxWait.queue==200);
    assert(rate.nxWait.fence==200 && rate.nxWait.gpu==1000 && rate.nxWait.map==266);
    assert(rate.nxWait.touches==1 && rate.nxWait.age==1100 && rate.nxWait.touchLatch==16766);
    auto &r=rate.nxRate;
    assert(r.count==1 && r.elapsed==16666 && r.advances==2 && r.late==0);
    assert(r.cache==1000 && r.convert==8000 && r.post==1000 && r.latch==4000);
    sample(70000,2);
    assert(rate.nxWait.touches==1);
    assert(r.count==2 && r.late==1 && r.peak==33334);
    sample(800000,44);
    assert(!r.count && !r.advances && !r.elapsed);
    sample(830000,45);
    rate.nxSubmitSource=rate.nxIntfFrame;
    sample(860000,8000);
    assert(!r.count && !r.elapsed);
    rate.nxRateComplete(880000,8001);
    assert(!r.last);
}
