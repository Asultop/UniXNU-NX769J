// SPDX-License-Identifier: BSD-2-Clause-Patent
// Keep the A750 and GOP handoff ABI in the same kernel as the driver graph.
#include "Nx769jGpuPresenter.inc"
#include "Nx769jDirectLatch.h"
#include "Nx769jPixelProof.h"
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOPlatformExpert.h>
#include <libkern/c++/OSArray.h>
#include <mach/mach_time.h>
#include <NativeHalfCodes.h>
#include <kern/clock.h>
extern "C" {
#include "Nx769jFenceWake.inc"
}
extern "C" unsigned native_legacy_refresh_hz(void);
extern "C" void nx769j_preview_start(void);
extern "C" bool nx769j_preview_copy(const volatile uint32_t *, uint32_t, uint32_t, uint32_t, uint32_t);
extern "C" void nx769j_gc_status(void);
namespace {
struct ResidentSwap {
    IOLock *gate;
    IOMemoryDescriptor *input;
    bool pending;
    int result;
    bool leaseProbe;
};
static ResidentSwap swap;
static IOService *residentPresenter;
static uint64_t presentFirstTicks, presentLastTicks;
static uint32_t presentOffers, presentCompletions, previewCopies;

// Exercise the same scanout lease and Method 19 submission as DIRECT.
// The DPU retains its current source while this one offscreen job runs.
static bool offerLeaseProbe()
{
    static bool attempted;
    unsigned enabled = 0;
    if (attempted || presentCompletions < 120 ||
        !PE_parse_boot_argn("nx769j-lease-probe", &enabled, sizeof(enabled)) ||
        enabled != 1 || nx769j_dpu_pipe_mask() != 3) {
        return false;
    }
    attempted = true;
    // R89 pairs VIG0 and VIG1 at the same splash address. Refuse a lease
    // unless the current pair still points at the firmware framebuffer.
    auto *mdss = IODeviceMemory::withRange(0x0ae00000, 0x17000);
    auto *view = mdss ? mdss->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    if (mdss) mdss->release();
    if (!view) return false;
    auto *registers = reinterpret_cast<volatile const uint32_t *>(view->getVirtualAddress());
    const bool safe = registers && view->getLength() >= 0x17000 &&
        (registers[0x16018 / 4] & 3u) == 0 &&
        registers[0x5014 / 4] == 0xe3940000u &&
        registers[0x7014 / 4] == 0xe3940000u &&
        registers[0x5024 / 4] == 4464 && registers[0x7024 / 4] == 4464 &&
        (registers[0x16018 / 4] & 3u) == 0;
    view->release();
    if (!safe) {
        printf("NX769J lease probe splash=refused\n");
        return false;
    }
    if (!nx769j_gc_reserve(0)) {
        printf("NX769J lease probe reserve=refused\n");
        return false;
    }
    printf("NX769J lease probe reserve=0 completed=%u\n", presentCompletions);
    return true;
}

static IOMemoryMap *mapDevice(uint64_t base, uint64_t bytes)
{
    IODeviceMemory *memory = IODeviceMemory::withRange(base, bytes);
    IOMemoryMap *view = memory ? memory->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    if (memory) memory->release();
    return view;
}

// After the offscreen lease succeeds, flip both VIGs to that slot once,
// confirm the hardware latch, then restore the firmware framebuffer.
static void probeDirectLatch(unsigned slot)
{
    if (slot != 0) {
        printf("NX769J DIRECT latch slot=%u refused\n", slot);
        return;
    }
    IOMemoryMap *mdss = mapDevice(0x0ae00000, nx769j_direct_latch::kMdssBytes);
    IOMemoryMap *page = mapDevice(nx769j_direct_latch::kSlot0, frameBytes);
    auto *registers = mdss ? reinterpret_cast<volatile uint32_t *>(mdss->getVirtualAddress()) : nullptr;
    auto *pixels = page ? reinterpret_cast<const volatile uint32_t *>(page->getVirtualAddress()) : nullptr;
    if (!registers || mdss->getLength() < nx769j_direct_latch::kMdssBytes ||
        !pixels || page->getLength() < frameBytes) {
        printf("NX769J DIRECT latch map=failed\n");
        OSSafeReleaseNULL(page);
        OSSafeReleaseNULL(mdss);
        return;
    }
    __asm__ volatile("dsb sy" ::: "memory");
    const uint32_t hash = nx769j_pixel::digest(pixels);
    auto read = [&](uint32_t offset) { return registers[offset / 4]; };
    auto write = [&](uint32_t offset, uint32_t value) {
        registers[offset / 4] = value;
        __asm__ volatile("dsb sy" ::: "memory");
    };
    auto wait = [](unsigned us) { IODelay(us); };
    uint32_t shown = 0, restored = 0;
    const bool latched = nx769j_direct_latch::flipAndConfirm(
        read, write, wait, nx769j_direct_latch::kSlot0, &shown);
    bool recovered = nx769j_direct_latch::flipAndConfirm(
        read, write, wait, nx769j_direct_latch::kSplash, &restored);
    if (!recovered) {
        recovered = nx769j_direct_latch::flipAndConfirm(
            read, write, wait, nx769j_direct_latch::kSplash, &restored);
    }
    printf("NX769J DIRECT latch slot=0 confirmed=%u restore=%u frame=%u..%u hash=%x left=%x right=%x\n",
           unsigned(latched), unsigned(recovered), shown, restored, hash,
           registers[(nx769j_direct_latch::kVig0 + 0x14) / 4],
           registers[(nx769j_direct_latch::kVig1 + 0x14) / 4]);
    page->release();
    mdss->release();
}

static void samplePreview(uintptr_t pixels)
{
    if (!pixels) return;
    nx769j_preview_copy(reinterpret_cast<const volatile uint32_t *>(pixels),
                        1116, 2480, ++previewCopies, 1116);
}

static void reportPresentation(void)
{
    if (!presentFirstTicks) { presentFirstTicks=presentLastTicks; return; }
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(presentLastTicks - presentFirstTicks, &ns);
    if (!ns) return;
    const uint64_t fpsMilli = (uint64_t(60) * 1000000000000ULL) / ns;
    if ((presentCompletions % 60) == 1) {
        printf("NX769J PRESENT offers=%u completions=%u fps_milli=%llu panel_hz=%u\n",
               presentOffers,presentCompletions,(unsigned long long)fpsMilli,
               native_legacy_refresh_hz());
        presentFirstTicks=presentLastTicks;
    }
}
}
extern "C" bool nx769j_resident_presenter_start(void) {
    if (residentPresenter) return true;
    PE_Video video={};
    if (PE_current_console(&video) || video.v_baseAddr!=0xe3940000ULL ||
        video.v_width!=1116 || video.v_height!=2480 || video.v_rowBytes!=4464 ||
        video.v_depth!=32 || video.v_rotate) return false;
    IORegistryEntry *entry=IORegistryEntry::fromPath("/arm-io/disp0",gIODTPlane);
    IOService *nub=OSDynamicCast(IOService,entry);
    IOService *home=IOService::getResourceService();
    if (!nub || !home) { OSSafeReleaseNULL(entry);return false; }
    if (!nub->getProperty(gIODeviceMemoryKey)) {
        IODeviceMemory *memory=IODeviceMemory::withRange(video.v_baseAddr,frameBytes);
        const OSObject *objects[]={memory};
        OSArray *ranges=memory ? OSArray::withObjects(objects,1) : nullptr;
        OSSafeReleaseNULL(memory);
        if (!ranges) { entry->release();return false; }
        nub->setDeviceMemory(ranges);
        ranges->release();
    }
    IOService *presenter=native_gop_presenter_create();
    if (presenter) native_gop_presenter_set_source(presenter,nub);
    bool attached=presenter && presenter->init() && presenter->attach(home);
    bool started=attached && presenter->start(home);
    if (!started) {
        if (attached) presenter->detach(home);
        OSSafeReleaseNULL(presenter);
    } else residentPresenter=presenter;
    entry->release();
    if (started) nx769j_preview_start();
    return started;
}

extern "C" void nx769j_preview_status(void) {
    nx769j_gc_status();
    printf("NX769J PRESENT offers=%u completions=%u copies=%u panel_hz=%u\n",
           presentOffers, presentCompletions, previewCopies, native_legacy_refresh_hz());
}
extern "C" void native_legacy_gpu_complete(void *display,int status) {
    if (display!=&swap || !swap.gate) return;
    IOLockLock(swap.gate);
    if (swap.pending) {
        swap.result=status;
        swap.pending=false;
        IOLockWakeup(swap.gate,&swap,false);
    }
    IOLockUnlock(swap.gate);
}

// Only AppleCLCD's copy work loop enters this path. Keep the frame queued
// across a late GPU reply. Never reuse the source on a timed-out wait.
extern "C" bool nx769j_resident_present(IOMemoryDescriptor *memory, uint64_t stride,
                                        uintptr_t source, uintptr_t pixels, bool compositorFrame) {
    if (!memory || !source || !pixels) return false;
    unsigned mode=1;
    PE_parse_boot_argn("fb-half",&mode,sizeof(mode));
    if (swap.input || (residentPresenter && compositorFrame && nx769j_gc_target())) {
        if (!swap.gate) swap.gate=IOLockAlloc();
        if (!swap.gate) return false;
        IOLockLock(swap.gate);
        if (!swap.input) {
            swap.input=memory;
            swap.pending=true;
            swap.leaseProbe=offerLeaseProbe();
            IOLockUnlock(swap.gate);
            bool accepted=native_gop_gpu_offer(residentPresenter,&swap,memory,stride,1116,2480,
                mode==2 ? NGP_RGBA16F_ENCODED : NGP_RGBA16F_LINEAR);
            IOLockLock(swap.gate);
            if (accepted) ++presentOffers;
            else {
                if (swap.leaseProbe) {
                    nx769j_gc_release_slot();
                    swap.leaseProbe=false;
                }
                swap.pending=false;
                swap.result=kIOReturnNotReady;
            }
        }
        if (swap.input!=memory) { IOLockUnlock(swap.gate); return false; }
        uint64_t deadline;
        clock_interval_to_deadline(12,kMillisecondScale,&deadline);
        while (swap.pending && mach_absolute_time()<deadline)
            if (IOLockSleepDeadline(swap.gate,&swap,deadline,THREAD_ABORTSAFE)!=THREAD_AWAKENED) break;
        if (swap.pending) { IOLockUnlock(swap.gate); return false; }
        bool converted=swap.result==kIOReturnSuccess;
        if (swap.leaseProbe) {
            if (swap.result==kIOReturnSuccess) probeDirectLatch(0);
            const int slot=nx769j_gc_release_slot();
            printf("NX769J lease probe result=%x slot=%d\n", unsigned(swap.result), slot);
            swap.leaseProbe=false;
            // The worker may have written the leased page instead of staging.
            // Render this frame through the existing CPU conversion below.
            converted=false;
        }
        swap.input=nullptr;
        IOLockUnlock(swap.gate);
        auto *output=nx769j_gc_target();
        if (converted && output && output->getLength()>=frameBytes && output->getBytesNoCopy()) {
            memcpy(reinterpret_cast<void *>(pixels),output->getBytesNoCopy(),frameBytes);
            __asm__ volatile("dsb sy" ::: "memory");
            presentLastTicks=mach_absolute_time();
            ++presentCompletions;
            reportPresentation();
            samplePreview(pixels);
            return true;
        }
    }
    // Before the worker opens, convert without FP instructions using the
    // same thresholds as the legacy GopFramebuffer path. Exclude CPU frames
    // from the GPU rate.
    static uint8_t table[32768];
    static bool built;
    if (!built) {
        const uint16_t *limits=mode==2 ? native_half::kEncoded : native_half::kLinear;
        unsigned code=0;
        for (unsigned bits=0;bits<=0x7c00;++bits) {
            while (code<255 && bits>=limits[code]) ++code;
            table[bits]=uint8_t(code);
        }
        built=true;
    }
    for (unsigned y=0;y<2480;++y) {
        auto *row=reinterpret_cast<const uint16_t *>(source+y*stride);
        auto *dst=reinterpret_cast<volatile uint32_t *>(pixels+y*4464);
        for (unsigned x=0;x<1116;++x,row+=4) {
            auto channel=[](uint16_t v)->uint32_t { return v<32768 ? table[v] : 0; };
            dst[x]=0xff000000u|(channel(row[0])<<16)|(channel(row[1])<<8)|channel(row[2]);
        }
    }
    __asm__ volatile("dsb sy" ::: "memory");
    samplePreview(pixels);
    return true;
}
