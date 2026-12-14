// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP inherited survey or explicit CX preparation. The A750 command path and the A740 ABI stay unlinked.
#include <IOKit/IOLib.h>
#include <mach/vm_prot.h>
#include "CxPrepare.h"
#ifdef NX769J_STAGE_GMU
#include "GmuStage.h"
#include "Nx769jGmuImage.h"
#endif
#include <pexpert/pexpert.h>
#include "GpuReadPolicy.h"
#include "../../battery/adsp/CmdDb.h"

extern "C" vm_offset_t ml_io_map_with_prot(vm_offset_t, vm_size_t, vm_prot_t);
extern "C" void nx769j_gpu_survey(unsigned prepare_cx);
extern "C" unsigned nx769j_opp_cx_ready(void);

namespace {
struct Windows {
    volatile uint32_t *word[GGP_WINDOWS];
    bool request;
};

// No mapping of a downstream window until the preceding gates pass. The
// read policy allows 3 GCC, 5 GPUCC and 5 global SMMU registers. No GX.
int readRegister(void *ctx, unsigned window, uint32_t offset, uint32_t *value) {
    if (!hgr_allowed(window, offset)) return 1;
    auto &words = static_cast<Windows *>(ctx)->word[window];
    if (!words) {
        const bool writable = window == GGP_GPUCC && static_cast<Windows *>(ctx)->request;
        words = reinterpret_cast<volatile uint32_t *>(ml_io_map_with_prot(
            hgr_base[window], hgr_size[window], writable ? VM_PROT_READ | VM_PROT_WRITE : VM_PROT_READ));
        if (!words) return 2;
    }
    *value = words[offset / 4];
    __asm__ volatile("dmb oshld" ::: "memory");
    return 0;
}

int change(void *ctx, uint32_t off, uint32_t before, uint32_t after) {
    auto &windows = *static_cast<Windows *>(ctx);
    uint32_t actual = 0;
    if (!windows.request || !nx_gpu::permitted(off, before, after) ||
        !nx769j_opp_cx_ready() || readRegister(ctx, GGP_GPUCC, off, &actual) || actual != before) return 1;
    windows.word[GGP_GPUCC][off / 4] = after;
    __asm__ volatile("dsb sy" ::: "memory");
    return 0;
}

bool supervised() {
    auto arg = [](const char *key, unsigned expected) {
        unsigned v = 0;
        return PE_parse_boot_argn(key, &v, sizeof(v)) && v == expected;
    };
    unsigned other = 0;
    return arg("nx769j-gpu-cx", 1) && arg("nx769j-cdc-early", 1) && arg("nx769j-cdc-wd", 1) &&
           arg("nx769j-epss", 1) && arg("nx769j-root", 1) && arg("nx769j-ufs-ro", 1) &&
           arg("data-persist", 0) && arg("sheng-data-persist", 0) && arg("offline-legacy-cpu-present", 1) &&
           !PE_parse_boot_argn("nx769j-gpu-ro", &other, sizeof(other)) &&
           !PE_parse_boot_argn("nx769j-gpu", &other, sizeof(other)) &&
           !PE_parse_boot_argn("gpu-addon", &other, sizeof(other));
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

extern "C" void nx769j_gpu_survey(unsigned prepare_cx) {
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
#ifdef NX769J_STAGE_GMU
    // One inactive CPU image. No IOVA is installed, no clock or stream is
    // requested and the memory is released before any register access.
    unsigned opt = 0;
    if (!prepare_cx && PE_parse_boot_argn("nx769j-gmu-plan", &opt, sizeof(opt)) && opt == 1) {
        namespace gmu = nx_gpu::gmu;
        auto *storage = static_cast<uint8_t *>(IOMallocData(gmu::StageBytes));
        gmu::Stage staged = {};
        const auto status = gmu::stage({nx769jGmuImage, sizeof(nx769jGmuImage)}, storage, gmu::StageBytes, staged);
        if (storage) IOFreeData(storage, gmu::StageBytes);
        printf("NX769J GPU GMU plan=%u ext=%u tcm=%u queues=%u first=%x last=%x mapped=0\n",
               unsigned(status), staged.layout.externalBytes, staged.layout.tcmBytes,
               status == gmu::Status::Ok ? gmu::QueueCount : 0, staged.firstRing, staged.lastRing);
    }
#endif
    Windows windows = {};
    if (prepare_cx && (!supervised() || !nx769j_opp_cx_ready())) {
        printf("NX769J GPU CX refused: supervisor or thermal state\n");
        return;
    }
    windows.request = prepare_cx == 1;
    const ggp_io io = {&windows, readRegister};
    ggp_report r = {};
    ggp_observe(&io, &r);
    printf("NX769J GPU gates stage=%u valid=0x%x window=%u off=0x%x observed=0x%x error=%d\n",
           r.stage, r.valid_fields, r.window, r.offset, r.observed, r.io_error);
    printf("NX769J GPU clocks cfg=%x memnoc=%x dvm=%x cx=%x hw=%x ahb=%x smmu=%x gmu=%x\n",
           r.cfg, r.memnoc, r.dvm, r.cx, r.cx_hw, r.ahb, r.smmu_clock, r.gmu_clock);
    if (windows.request && r.stage == GGP_CX_OFF) {
        nx_gpu::Progress p = {};
        const nx_gpu::CxIo bus = {io, change, [](unsigned us) { IODelay(us); }};
        ggp_report after = {};
        const auto result = nx_gpu::prepare(bus, r, after, p);
        printf("NX769J GPU CX status=%u writes=%u wait_us=%u off=%x value=%x mask=%x cx=%x hw=%x ahb=%x vote=%x\n",
               unsigned(result), p.writes, p.waited, p.offset, p.value, after.valid_fields,
               after.cx, after.cx_hw, after.ahb, after.smmu_clock);
        r = after;
    }
    if (r.stage == GGP_OBSERVED)
        printf("NX769J GPU GR0 scr0=%x id=%x,%x,%x gfsr=%x\n", r.scr0, r.id0, r.id1, r.id2, r.fault);
}
