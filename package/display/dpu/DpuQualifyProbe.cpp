// SPDX-License-Identifier: BSD-2-Clause-Patent
// Read-only handoff check before a panel switch or a display stream change.
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOLib.h>
#include <pexpert/pexpert.h>

#include "DpuQualify.h"
#include "../Nx769jPanelRefresh.h"

extern "C" unsigned native_legacy_refresh_hz(void) __attribute__((weak));

namespace {

struct Region {
    uint64_t base;
    uint32_t length;
    IOMemoryMap *map;
};

IOMemoryMap *mapWindow(uint64_t base, uint64_t length)
{
    IODeviceMemory *memory = IODeviceMemory::withRange(base, length);
    IOMemoryMap *map = memory ? memory->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    if (memory) memory->release();
    return map;
}

} // namespace

extern "C" bool nx769j_dpu_qualify_probe(void)
{
    uint32_t enabled = 1;
    PE_parse_boot_argn("nx769j-dpu", &enabled, sizeof(enabled));
    if (enabled != 1) return false;

    const nx769j_dpu::Layout layout = nx769j_dpu::sm8650();
    Region regions[] = {
        {layout.gccBase, layout.gccLength, nullptr},
        {layout.dispCcBase, layout.dispCcLength, nullptr},
        {layout.mdssBase, layout.mdssLength, nullptr},
        {layout.dsiBase, layout.dsiLength, nullptr},
    };
    bool mapped = true;
    for (Region &region : regions) {
        region.map = mapWindow(region.base, region.length);
        mapped = mapped && region.map && region.map->getVirtualAddress();
    }
    if (!mapped) {
        for (Region &region : regions) OSSafeReleaseNULL(region.map);
        printf("NX769J DPU qualify=no-window mapping=failed\n");
        return false;
    }

    unsigned reads = 0;
    const auto read = [&](uint64_t address) -> uint32_t {
        for (const Region &region : regions) {
            if (address < region.base || address - region.base > uint64_t(region.length) - sizeof(uint32_t))
                continue;
            const volatile uint32_t *words = reinterpret_cast<const volatile uint32_t *>(region.map->getVirtualAddress());
            ++reads;
            return words[(address - region.base) / sizeof(uint32_t)];
        }
        return 0xffffffffu;
    };
    const auto settle = [](uint32_t nanoseconds) {
        IOSleep((nanoseconds + 999999u) / 1000000u);
    };

    const unsigned hz = native_legacy_refresh_hz ? native_legacy_refresh_hz() : 0;
    const uint32_t hTotal = hz == 120 ? 1226 : 1708;
    nx769j_dpu::Panel panel{1116, 2480, hTotal, 2552, 4464, 0xe3940000ull, 1, 1, 0};
    nx769j_dpu::Counters counters{};
    nx769j_panel::FrameWindow window{};
    const auto check = [&]() {
        // Keep register selection behind the generic power and identity gates.
        const auto sample = [&](uint64_t address) {
            if (address == nx769j_panel::kIntfBase + nx769j_panel::kIntfFrame)
                return window.sample(read);
            return read(address);
        };
        return nx769j_dpu::qualify(sample, settle, layout, panel, 50000000u, counters);
    };
    auto verdict = check();
    // The firmware can leave either of the two Magic9 horizontal totals.
    if (verdict == nx769j_dpu::Verdict::IntfTotal && counters.intfTotal == 1226u * panel.vTotal) {
        panel.hTotal = 1226;
        verdict = check();
    }
    printf("NX769J DPU qualify=%s reads=%u ahb=0x%x gdscr=0x%x mdss=0x%x ctl=0x%x/0x%x pipes=0x%x "
           "vig=0x%x/%x/%x/%x dsi=0x%x intf=%u total=%u frame=%u..%u line=%u..%u delta=%u rate=%u mode=%u htotal=%u counter=0x%x\n",
           nx769j_dpu::name(verdict), reads, counters.displayAhb, counters.displayCore, counters.mdssId,
           counters.ctlIntf, counters.ctlFlush2, counters.ctlFetch, counters.vigSz, counters.vigSxy, counters.vigAdr,
           counters.vigStr, counters.dsiCtrl, counters.intfEnable, counters.intfTotal, counters.frame[0], counters.frame[1],
           counters.line[0], counters.line[1], counters.frames, counters.milliHz, hz, panel.hTotal, window.offset);

    for (Region &region : regions) OSSafeReleaseNULL(region.map);
    return verdict == nx769j_dpu::Verdict::Ok;
}
