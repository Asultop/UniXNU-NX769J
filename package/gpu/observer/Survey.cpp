// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP observation only. The A750 command path and the A740 ABI stay unlinked.
#include <IOKit/IOLib.h>
#include <mach/vm_prot.h>
#include "GpuPowerObserve.h"
#include "GpuReadPolicy.h"
#include "../../battery/adsp/CmdDb.h"

extern "C" vm_offset_t ml_io_map_with_prot(vm_offset_t, vm_size_t, vm_prot_t);
extern "C" void nx769j_gpu_survey(void);

namespace {
struct Windows {
    const volatile uint32_t *word[GGP_WINDOWS];
};

// No mapping of a downstream window until the preceding gates pass. The
// read policy allows 3 GCC, 5 GPUCC and 5 global SMMU registers. No GX.
int readRegister(void *ctx, unsigned window, uint32_t offset, uint32_t *value) {
    if (!hgr_allowed(window, offset)) return 1;
    auto &words = static_cast<Windows *>(ctx)->word[window];
    if (!words) {
        words = reinterpret_cast<const volatile uint32_t *>(
            ml_io_map_with_prot(hgr_base[window], hgr_size[window], VM_PROT_READ));
        if (!words) return 2;
    }
    *value = words[offset / 4];
    __asm__ volatile("dmb oshld" ::: "memory");
    return 0;
}

// Compare with the ARC resources common to both stock AOP images. An ARC
// index is meaningful only within that resource. Never submit a vote here.
template<unsigned N>
bool matches(const nx769j_power::Resource &r, uint32_t address, const uint16_t (&levels)[N]) {
    if (r.address != address || r.count != N) return false;
    for (unsigned i = 0; i < N; ++i) if (r.levels[i] != levels[i]) return false;
    return true;
}
} // namespace

extern "C" void nx769j_gpu_survey(void) {
    using namespace nx769j_power;
    static constexpr uint16_t system[] = {0, 16, 64, 128, 192, 256, 320, 384, 416, 480};
    static constexpr uint16_t gfx[] = {0, 52, 56, 60, 64, 80, 128, 144, 192, 224, 256, 320, 384, 416, 432};
    auto db = reinterpret_cast<const volatile uint32_t *>(ml_io_map_with_prot(CmdDbBase, CmdDbSize, VM_PROT_READ));
    CmdDb words = {db, 0};
    Resource cx = {}, mx = {}, gpu = {};
    const bool rails = words.find("cx.lvl\0\0", 3, cx) && matches(cx, 0x30000, system) &&
                       words.find("mx.lvl\0\0", 3, mx) && matches(mx, 0x30010, system) &&
                       words.find("gfx.lvl\0", 3, gpu) && matches(gpu, 0x30050, gfx);
    printf("NX769J GPU ARC match=%u reads=%u cx=%u mx=%u gfx=%u\n",
           unsigned(rails), words.reads, cx.count, mx.count, gpu.count);
    if (!rails) return;
    Windows windows = {};
    const ggp_io io = {&windows, readRegister};
    ggp_report r = {};
    ggp_observe(&io, &r);
    printf("NX769J GPU gates stage=%u valid=0x%x window=%u off=0x%x observed=0x%x error=%d\n",
           r.stage, r.valid_fields, r.window, r.offset, r.observed, r.io_error);
    printf("NX769J GPU clocks cfg=%x memnoc=%x dvm=%x cx=%x hw=%x ahb=%x smmu=%x gmu=%x\n",
           r.cfg, r.memnoc, r.dvm, r.cx, r.cx_hw, r.ahb, r.smmu_clock, r.gmu_clock);
    if (r.stage == GGP_OBSERVED)
        printf("NX769J GPU GR0 scr0=%x id=%x,%x,%x gfsr=%x\n", r.scr0, r.id0, r.id1, r.id2, r.fault);
}
