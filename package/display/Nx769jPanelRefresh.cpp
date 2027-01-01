// SPDX-License-Identifier: BSD-2-Clause-Patent
// Magic9 refresh selection with measured rollback to 60 Hz.
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOLib.h>
#include <pexpert/pexpert.h>
#include <libkern/libkern.h>
#include <mach/mach_time.h>

#include "Nx769jBacklight.h"
#include "dpu/z60u/NX769JManual60.h"
#include <IOKit/IOLocks.h>

namespace {

IOMemoryMap *mapWindow(uint64_t base, uint64_t length)
{
    IODeviceMemory *memory = IODeviceMemory::withRange(base, length);
    IOMemoryMap *map = memory ? memory->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    if (memory) memory->release();
    return map;
}

IOMemoryMap *gDsi;
IOMemoryMap *gMdss;
IOMemoryMap *gManualDsi;
uint32_t gManualInherited;
uint32_t gHz = 60;
uint32_t gPairedMeasured;
bool gPaired120;
IOLock *gPanelLock;
bool gBlank;
int32_t gRequested;

uint32_t read32(uint64_t address)
{
    const uint64_t base = address >= nx769j_panel::kDsiBase &&
        address < nx769j_panel::kDsiBase + 0x1000 ? nx769j_panel::kDsiBase : nx769j_panel::kMdssBase;
    IOMemoryMap *map = base == nx769j_panel::kDsiBase ? gDsi : gMdss;
    if (!map || address < base || address - base > map->getLength() - sizeof(uint32_t))
        return 0xffffffffu;
    const volatile uint32_t *words = reinterpret_cast<const volatile uint32_t *>(map->getVirtualAddress());
    return words[(address - base) / sizeof(uint32_t)];
}

void write32(uint64_t address, uint32_t value)
{
    const uint64_t base = address >= nx769j_panel::kDsiBase &&
        address < nx769j_panel::kDsiBase + 0x1000 ? nx769j_panel::kDsiBase : nx769j_panel::kMdssBase;
    IOMemoryMap *map = base == nx769j_panel::kDsiBase ? gDsi : gMdss;
    if (!map || address < base || address - base > map->getLength() - sizeof(uint32_t)) return;
    volatile uint32_t *words = reinterpret_cast<volatile uint32_t *>(map->getVirtualAddress());
    words[(address - base) / sizeof(uint32_t)] = value;
#if defined(__aarch64__)
    __asm__ volatile("dsb sy" ::: "memory");
#else
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
}

void delayUs(uint32_t us)
{
    IODelay(us);
}

uint64_t clockUs()
{
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 1000u;
}

} // namespace

extern "C" unsigned native_legacy_refresh_hz(void)
{
    return __atomic_load_n(&gHz, __ATOMIC_ACQUIRE);
}

extern "C" bool nx769j_measured_fixed_refresh(void)
{
    return __atomic_load_n(&gPairedMeasured, __ATOMIC_ACQUIRE) == 60;
}

// DPU10 retains this mapping for the lifetime of the primary display.
// The 120 Hz panel and DBV paths never share this command owner.
extern "C" bool nx769j_manual_refresh_ready(void)
{
    return NxManual60::known(gManualInherited) && gManualDsi && !gPaired120;
}

extern "C" volatile uint32_t *nx769j_manual_refresh_window(uint32_t *mode)
{
    if (!mode || !nx769j_manual_refresh_ready()) return nullptr;
    *mode = gManualInherited;
    return reinterpret_cast<volatile uint32_t *>(gManualDsi->getVirtualAddress());
}

static void qualifyManual()
{
    using namespace nx769j_panel;
    const auto mode = read32(kIntfBase + kIntfAutoRefresh);
    const auto stable = [&]() {
        return NxManual60::known(mode) && read32(kIntfBase + kIntfAutoRefresh) == mode &&
            read32(kIntfBase + 0x284) == 9 && read32(kIntfBase + kIntfTearVsync) == NxManual60::PanelVsync &&
            read32(kMdssBase + 0x160fc) == 0x30000 && !read32(kMdssBase + 0x16018) &&
            read32(kMdssBase + 0x5014) == 0xe3940000 && read32(kMdssBase + 0x7014) == 0xe3940000;
    };
    // Measure the inherited divisor without rewriting it. The first
    // qualified pair will take ownership just before its first CTL_START.
    const unsigned ms = mode == NxManual60::Inherited ? 1100 : 250;
    const auto start = clockUs();
    const auto first = read32(kIntfBase + kIntfMdpFrame);
    if (stable()) IOSleep(ms);
    const auto last = read32(kIntfBase + kIntfMdpFrame);
    const auto elapsed = clockUs() - start;
    const uint64_t expected = elapsed * (mode == NxManual60::Live ? 30 : mode == NxManual60::OneTe ? 60 : 1);
    const uint64_t observed = uint64_t(last - first) * 1000000;
    if (stable() && first != UINT32_MAX && last != UINT32_MAX && observed &&
        elapsed >= ms * 1000u - 10000u && elapsed <= ms * 1000u + 50000u &&
        observed + 1000000 >= expected && observed <= expected + 1000000) {
        gManualDsi = mapWindow(kDsiBase, 0x1000);
        if (gManualDsi && gManualDsi->getPhysicalAddress() == kDsiBase &&
            gManualDsi->getLength() == 0x1000 && gManualDsi->getVirtualAddress() && stable()) {
            gManualInherited = mode;
            unsigned publish = 0;
            if (mode == NxManual60::OneTe && PE_parse_boot_argn("nx769j-fixed-refresh",&publish,sizeof(publish)) &&
                publish == 1) __atomic_store_n(&gPairedMeasured, 60u, __ATOMIC_RELEASE);
        } else OSSafeReleaseNULL(gManualDsi);
    }
    printf("NX769J DPU manual target=60 ready=%u ar=%x frames=%u us=%llu\n",
           unsigned(nx769j_manual_refresh_ready()), mode, last-first, (unsigned long long)elapsed);
}

extern "C" bool nx769j_paired_refresh_start(void)
{
    if (nx769j_manual_refresh_ready()) return true;
    __atomic_store_n(&gHz, 60u, __ATOMIC_RELEASE);
    gPaired120=false;
    __atomic_store_n(&gPairedMeasured, 0u, __ATOMIC_RELEASE);
    unsigned target=0;
    if(!PE_parse_boot_argn("vsync",&target,sizeof(target)) || (target!=60 && target!=120))return true;
    gMdss=mapWindow(nx769j_panel::kMdssBase,0x84000);
    if(!gMdss) {
        // No registers touched. Leave the inherited panel alone and allow
        // a 60 Hz GOP fallback. A failed hardware rollback still stops us.
        printf("NX769J PANEL paired result=mdss-map-failed published=60\n");
        return true;
    }
    if (target == 60) {
        qualifyManual();
        OSSafeReleaseNULL(gMdss);
        return true; // No timing writes. Unqualified hardware stays on GOP.
    }
    nx769j_panel::AutoCadence cadence{};
    const bool ok=cadence.run(read32,write32,[](unsigned ms){IOSleep(ms);},clockUs);
    printf("NX769J DPU cadence target=60 measured=%u ar=%x..%x attempted=%u before=%u/%llu after=%u/%llu\n",
           unsigned(ok),cadence.saved,cadence.finalValue,unsigned(cadence.attempted),cadence.before,
           (unsigned long long)cadence.beforeUs,cadence.after,(unsigned long long)cadence.afterUs);
    bool recovered=true;
    if (target==120 && ok && cadence.finalValue==0x80000001) {
        gDsi=mapWindow(nx769j_panel::kDsiBase,0x1000);
        if (gDsi) {
            auto wait=[](uint32_t us) {
                if (us>=1000 && !(us%1000)) IOSleep(us/1000);
                else delayUs(us);
            };
            nx769j_panel::Switcher<decltype(read32),decltype(write32),decltype(wait)>
                sw{read32,write32,wait,clockUs};
            const auto result=sw.paired120();
            recovered=result!=nx769j_panel::Result::RollbackFailed;
            if (result==nx769j_panel::Result::Ok && sw.measuredHz==120)
                __atomic_store_n(&gHz,120u,__ATOMIC_RELEASE);
            printf("NX769J PANEL paired target=120 result=%s packets=%u first=%u/%u final=%u/%u published=%u trig=%x ctrl=%x status=%x irq=%x\n",
                   nx769j_panel::name(result),sw.packets,sw.firstFrames,sw.firstUs,sw.frames,sw.elapsedUs,
                   native_legacy_refresh_hz(),sw.trigger,read32(nx769j_panel::kDsiBase+nx769j_panel::kDsiCtrl),
                   read32(nx769j_panel::kDsiBase+nx769j_panel::kDsiStatus),
                   read32(nx769j_panel::kDsiBase+nx769j_panel::kDsiCmdDmaCtrl));
            OSSafeReleaseNULL(gDsi);
            gPaired120 = result==nx769j_panel::Result::Ok && sw.measuredHz==120 && sw.packets==38;
            unsigned backlight=0;
            if (gPaired120 && PE_parse_boot_argn("backlight",&backlight,sizeof(backlight)) && backlight==1 &&
                !gPanelLock) gPanelLock=IOLockAlloc();
        } else printf("NX769J PANEL paired target=120 result=map-failed published=60\n");
    }
    OSSafeReleaseNULL(gMdss);
    if(!recovered)return false;
    return ok || (cadence.attempted && cadence.finalValue==cadence.saved) ||
           (!cadence.attempted && cadence.saved==0x80000002);
}

extern "C" bool nx769j_panel_refresh_start(void)
{
    uint32_t target = 120;
    PE_parse_boot_argn("vsync", &target, sizeof(target));
    PE_parse_boot_argn("nx769j-panel-hz", &target, sizeof(target));
    if (!target) {
        __atomic_store_n(&gHz, 60, __ATOMIC_RELEASE);
        return false;
    }
    if (target != 60 && target != 90 && target != 120) target = 120;

    gDsi = mapWindow(nx769j_panel::kDsiBase, 0x1000);
    gMdss = mapWindow(nx769j_panel::kMdssBase, 0x84000);
    if (!gDsi || !gMdss) {
        OSSafeReleaseNULL(gDsi);
        OSSafeReleaseNULL(gMdss);
        __atomic_store_n(&gHz, 60, __ATOMIC_RELEASE);
        printf("NX769J PANEL refresh target=%u result=map-failed\n", target);
        return false;
    }

    nx769j_panel::Switcher<decltype(read32), decltype(write32), decltype(delayUs)> switcher{
        read32, write32, delayUs, clockUs
    };
    const uint32_t measured = switcher.run(target);
    const unsigned published = switcher.result == nx769j_panel::Result::Ok ? target : 60;
    __atomic_store_n(&gHz, published, __ATOMIC_RELEASE);
    printf("NX769J PANEL refresh target=%u result=%s measured=%u frames=%u packets=%u before=%u published=%u elapsed_us=%u counter=0x%x\n",
           target, nx769j_panel::name(switcher.result), measured, switcher.frames, switcher.packets,
           switcher.previousHz, published, switcher.elapsedUs, switcher.frameOffset);

    OSSafeReleaseNULL(gDsi);
    OSSafeReleaseNULL(gMdss);
    return switcher.result == nx769j_panel::Result::Ok ||
        ((switcher.result == nx769j_panel::Result::Measure ||
          switcher.result == nx769j_panel::Result::SendFailed) && measured == 60);
}

static bool gDbvFault;
static nx769j_panel::DbvTransaction gDbvTransaction{};
extern "C" bool nx769j_backlight_open(void)
{
    if (!gPaired120 || gDbvFault || gDsi || native_legacy_refresh_hz() != 120) return false;
    gDsi = mapWindow(nx769j_panel::kDsiBase, 0x1000);
    if (gDsi && gDsi->getPhysicalAddress() == nx769j_panel::kDsiBase &&
        gDsi->getLength() == 0x1000 && gDsi->getVirtualAddress()) return true;
    OSSafeReleaseNULL(gDsi);
    return false;
}

extern "C" void nx769j_backlight_close(void)
{
    // Stop never waits for an outstanding transaction or resets a mixed owner.
    if(gDbvTransaction.level)gDbvFault=true;
    OSSafeReleaseNULL(gDsi);
}

// Busy means nothing has been submitted. NotReady means this one
// command is in progress. Only the separate poll entry can retire it.
static IOReturn dbvResult(nx769j_panel::Transfer state)
{
    using namespace nx769j_panel;
    if (state == Transfer::Pending) return kIOReturnNotReady;
    if (state == Transfer::Complete) return kIOReturnSuccess;
    if (state == Transfer::Busy) return kIOReturnBusy;
    gDbvFault = true;
    if(gDbvTransaction.level)
        printf("NX769J DSI0 incomplete ack_sent=%u polls=%u elapsed_us=%llu\n",
               unsigned(gDbvTransaction.ackSent),gDbvTransaction.polls,
               (unsigned long long)(clockUs()-gDbvTransaction.startedUs));
    printf("NX769J DBV fault=%u ctrl=%x status=%x irq=%x fifo=%x\n",
           unsigned(state),read32(kDsiBase+kDsiCtrl),read32(kDsiBase+kDsiStatus),
           read32(kDsiBase+kDsiCmdDmaCtrl),read32(kDsiBase+kDsiCmdModeDma));
    return kIOReturnIOError;
}


// The upstream display calls setProperties synchronously. Serialize one
// DCS 0x51 command through acknowledgement, never retrigger on a timeout.
static IOReturn setDbvLocked(int32_t target) {
    if (gBlank || gDbvFault || !nx769j_backlight_open()) return kIOReturnOffline;
    auto result = gDbvTransaction.begin(target,read32,write32,delayUs,clockUs);
    while (result==nx769j_panel::Transfer::Pending) {
        IOSleep(1);
        result=gDbvTransaction.poll(target,read32,write32,delayUs,clockUs);
    }
    const auto status=dbvResult(result);
    nx769j_backlight_close();
    return status;
}
extern "C" IOReturn qcom_dsi_backlight_set_level(int32_t level) {
    if (!nx769j_panel::normalDbv(level)) return kIOReturnBadArgument;
    if (!gPanelLock) return kIOReturnOffline;
    IOLockLock(gPanelLock);
    gRequested=level;
    const auto status=setDbvLocked(level);
    IOLockUnlock(gPanelLock);
    return status;
}

// GOP owns blank/unblank. Serialize its transitions with outstanding DBV
// writes and reapply the last non-HBM level after a logical wake.
extern "C" void sheng_display_standby_notify(bool off) {
    if (!gPanelLock) return;
    IOLockLock(gPanelLock);
    const bool restore=gBlank && !off && gRequested;
    gBlank=off;
    if (restore) (void)setDbvLocked(gRequested);
    IOLockUnlock(gPanelLock);
}
extern "C" void sheng_display_standby_wait_awake(void) {
    sheng_display_standby_notify(false);
}
