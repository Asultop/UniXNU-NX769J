// SPDX-License-Identifier: BSD-2-Clause-Patent
// Magic9 refresh selection with measured rollback to 60 Hz.
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOLib.h>
#include <pexpert/pexpert.h>
#include <libkern/libkern.h>
#include <mach/mach_time.h>

#include "Nx769jPanelRefresh.h"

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
uint32_t gHz = 60;
uint32_t gPairedMeasured;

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

extern "C" bool nx769j_paired_refresh_start(void)
{
    __atomic_store_n(&gHz, 60u, __ATOMIC_RELEASE);
    __atomic_store_n(&gPairedMeasured, 0u, __ATOMIC_RELEASE);
    unsigned target=0;
    if(!PE_parse_boot_argn("vsync",&target,sizeof(target)) || (target!=60 && target!=120))return true;
    gMdss=mapWindow(nx769j_panel::kMdssBase,0x84000);
    if(!gMdss)return false;
    nx769j_panel::AutoCadence cadence{};
    const bool ok=cadence.run(read32,write32,[](unsigned ms){IOSleep(ms);},clockUs);
    // R73 and R73b stalled with two accepted swaps still outstanding.
    // The measured display property remains opt-in for diagnosis.
    unsigned publish=0;
    PE_parse_boot_argn("nx769j-fixed-refresh",&publish,sizeof(publish));
    if (target==60 && publish==1 && ok && cadence.finalValue==0x80000001)
        __atomic_store_n(&gPairedMeasured,60u,__ATOMIC_RELEASE);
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
