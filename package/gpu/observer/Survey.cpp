// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP inherited survey or explicit CX preparation. The A750 command path and the A740 ABI stay unlinked.
#include <IOKit/IOLib.h>
#include <mach/vm_prot.h>
#include "CxPrepare.h"
#include "GmuOwnership.h"
#include "GmuPerf.h"
#ifdef NX769J_STAGE_GMU
#include "GmuHandoff.h"
#include "GmuCache.h"
#include <machine/machine_routines.h>
#include "Nx769jGmuImage.h"
#endif
#include <pexpert/pexpert.h>
#include "GpuReadPolicy.h"
#include "../../battery/adsp/CmdDb.h"

extern "C" vm_offset_t ml_io_map_with_prot(vm_offset_t, vm_size_t, vm_prot_t);
extern "C" void nx769j_gpu_survey(unsigned prepare_cx);
extern "C" unsigned nx769j_gpu_preflight(void);
extern "C" void nx769j_gpu_release_private(void);
extern "C" unsigned nx769j_opp_cx_ready(void);

namespace {
#ifdef NX769J_STAGE_GMU
namespace gmu = nx_gpu::gmu;
using Scratch = gmu::PrivateImage;
// A single SMP worker owns this private image until it finishes the survey.
// The hardware never receives a TTBR or IOVA on this path.
gmu::Handoff pending;

uint64_t physical(const void *p) { return ml_vtophys(reinterpret_cast<vm_offset_t>(p)); }
gmu::Firmware firmware() { return {nx769jGmuImage, sizeof(nx769jGmuImage)}; }
#endif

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
           arg("nx769j-epss", 1) && arg("nx769j-bcl", 1) && arg("nx769j-root", 1) && arg("nx769j-ufs-ro", 1) &&
           arg("data-persist", 0) && arg("sheng-data-persist", 0) && arg("offline-legacy-cpu-present", 1) &&
           !PE_parse_boot_argn("nx769j-gpu-ro", &other, sizeof(other)) &&
           !PE_parse_boot_argn("nx769j-gpu", &other, sizeof(other)) &&
           !PE_parse_boot_argn("gpu-addon", &other, sizeof(other));
}

// Separate from the five-register GR0 policy and only reachable after a
// successful cold CX transaction. Map context pages read-only on demand.
void surveyOwnership(Windows &windows, const ggp_report &s) {
    namespace own = nx_gpu::ownership;
    const volatile uint32_t *contexts = nullptr;
    auto ready = [&]() {
        if (!windows.request || !nx769j_opp_cx_ready()) return false;
        auto same = [&](unsigned window, uint32_t off, uint32_t expected) {
            uint32_t v;
            return !readRegister(&windows, window, off, &v) && v == expected;
        };
        return same(GGP_GPUCC, nx_gpu::Hw, s.cx_hw) && same(GGP_GPUCC, nx_gpu::Cx, s.cx) &&
               same(GGP_GPUCC, nx_gpu::Ahb, s.ahb) && same(GGP_GPUCC, nx_gpu::Vote, 1) &&
               same(GGP_SMMU, 0, s.scr0) && same(GGP_SMMU, 0x48, 0);
    };
    auto read = [&](uint32_t off, uint32_t &value) {
        if (!own::allowed(off)) return false;
        if (off < own::Context) {
            value = windows.word[GGP_SMMU][off / 4];
        } else {
            if (!contexts) {
                contexts = reinterpret_cast<const volatile uint32_t *>(ml_io_map_with_prot(
                    hgr_base[GGP_SMMU] + own::Context, own::Banks * own::Stride, VM_PROT_READ));
                if (!contexts || !ready()) return false;
            }
            value = contexts[(off - own::Context) / 4];
        }
        __asm__ volatile("dmb oshld" ::: "memory");
        return true;
    };
    own::Report report;
    const auto status = own::inspect(s, read, ready, report);
    printf("NX769J GPU SMMU scan=%u reads=%u last=%x valid=%x nonfault=%x sid5=%x active=%x slot=%u cb=%u mapped=0\n",
           unsigned(status), report.reads, report.last, report.valid, report.nonfault,
           report.matches, report.active, report.slot, report.bank);
    if (report.retainedSmr || report.retainedCb) {
        printf("NX769J GPU SMMU retained smr=%x all=%x any=%x cb=%x all=%x any=%x mapped=0\n",
               report.retainedSmr, report.smrAll, report.smrAny,
               report.retainedCb, report.cbAll, report.cbAny);
        // Preserve individual CB2..21 values from the existing two walks.
        // Aggregates alone cannot show which disabled controls vary at boot.
        static_assert(own::Banks == 22, "expected twenty non-graphics contexts");
        for (unsigned i = 0; i < own::Banks - 2; i += 4) {
            const auto *v = report.controls + i;
            printf("NX769J GPU SMMU controls first=%u values=%x,%x,%x,%x mapped=0\n",
                   i + 2, v[0], v[1], v[2], v[3]);
        }
    }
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

extern "C" unsigned nx769j_gpu_preflight(void) {
    using namespace nx769j_power;
    auto db = reinterpret_cast<const volatile uint32_t *>(ml_io_map_with_prot(CmdDbBase, CmdDbSize, VM_PROT_READ));
    CmdDb words = {db, 0};
    Resource cx = {}, mx = {}, gpu = {};
    const bool rails = words.find("cx.lvl\0\0", 3, cx) && matches(cx, 0x30000, nx_gpu::perf::System) &&
                       words.find("mx.lvl\0\0", 3, mx) && matches(mx, 0x30010, nx_gpu::perf::System) &&
                       words.find("gfx.lvl\0", 3, gpu) && matches(gpu, 0x30050, nx_gpu::perf::Graphics);
    printf("NX769J GPU ARC match=%u reads=%u cx=%u mx=%u gfx=%u\n",
           unsigned(rails), words.reads, cx.count, mx.count, gpu.count);
    if (!rails) return 0;
    unsigned opt = 0;
    if (!PE_parse_boot_argn("nx769j-gmu-plan", &opt, sizeof(opt))) return 1;
    if (opt != 1 || !PE_parse_boot_argn("nx769j-bcl", &opt, sizeof(opt)) || opt != 1) return 0;
#ifdef NX769J_STAGE_GMU
    if (!nx_gpu::bandwidth::identify(words)) {
        printf("NX769J GPU BW plan=0 reads=%u sent=0\n", words.reads);
        return 0;
    }
    // The SMMU uses 4K frames even with a larger host page size. Translate
    // each separately and keep all addresses private to this wired buffer.
    if (!pending.empty()) return 0;
    auto *tmp = static_cast<Scratch *>(IOMallocAligned(sizeof(Scratch), gmu::PageBytes));
    if (!tmp) {
        printf("NX769J GPU GMU tables=allocation failed mapped=0\n");
        return 0;
    }
    auto &staged = tmp->staged;
    staged = {};
    const auto fw = firmware();
    auto status = gmu::stage(fw, tmp->backing, gmu::StageBytes, staged);
    printf("NX769J GPU GMU plan=%u ext=%u tcm=%u queues=%u first=%x last=%x mapped=0\n",
           unsigned(status), staged.layout.externalBytes, staged.layout.tcmBytes,
           status == gmu::Status::Ok ? gmu::QueueCount : 0, staged.firstRing, staged.lastRing);
    if (status == gmu::Status::Ok) {
        status = gmu::stageTcm(fw, staged, tmp->tcm);
        if (status == gmu::Status::Ok) {
            const auto *t = tmp->tcm.transfers;
            printf("NX769J GPU GMU tcm=0 words=%u,%u,%u dst=%x,%x,%x written=0\n",
                   t[0].wordCount, t[1].wordCount, t[2].wordCount,
                   t[0].kgslWord, t[1].kgslWord, t[2].kgslWord);
        } else {
            printf("NX769J GPU GMU tcm=%u written=0\n", unsigned(status));
        }
    }
    if (status == gmu::Status::Ok) {
        for (size_t i = 0; i < gmu::BackingPages; ++i)
            tmp->pages[i] = physical(tmp->backing + i * gmu::PageBytes);
        for (size_t i = 0; i < gmu::TablePages; ++i)
            tmp->tables[i] = physical(tmp->words + i * (gmu::PageBytes / sizeof(uint64_t)));
        const auto frames = tmp->frames();
        status = gmu::buildTables(staged, frames, tmp->words, gmu::TableBytes);
        if (status == gmu::Status::Ok) status = gmu::bindRuntime(fw, *tmp, physical);
        printf("NX769J GPU GMU tables=%u pages=%u pt=%u ias=%u oas=%u mapped=0\n",
               unsigned(status), unsigned(gmu::BackingPages), unsigned(gmu::TablePages),
               gmu::TableInputBits, frames.outputBits);
    }
    if (status == gmu::Status::Ok) {
        const auto &r = tmp->runtime;
        printf("NX769J GPU DCVS plan=1 bin=0 levels=%u perf=%u bw=%x sent=0\n",
               nx_gpu::dcvs::Count, r.lowest.performance, r.lowest.bandwidth);
        printf("NX769J GPU PERF plan=1 fw=%x header=%x gpu=%u gmu=%u sent=0\n",
               nx_gpu::perf::Version, r.performance.words[0], nx_gpu::perf::GpuRows, nx_gpu::perf::GmuRows);
        printf("NX769J GPU BW plan=1 header=%x words=%u ddr=%u cnoc=%u sent=0\n",
               r.bus.words[0], nx_gpu::bandwidth::Words, r.bus.words[1], r.bus.words[2]);
        printf("NX769J GPU ACD plan=1 header=%x mask=%x rows=%u sent=0\n",
               r.headers[gmu::Runtime::AcdTable], r.acd.words[2], r.acd.words[4]);
        printf("NX769J GPU HFI plan=1 perf=%x bw=%x core=%x dcvs=%x sent=0\n",
               r.headers[gmu::Runtime::Performance], r.headers[gmu::Runtime::Bandwidth],
               r.headers[gmu::Runtime::CoreStart], r.headers[gmu::Runtime::Dcvs]);
        printf("NX769J GPU CTRL plan=1 count=%u lpac_id=%u cp_words=%u sent=0\n",
               unsigned(nx_gpu::features::Count), nx_gpu::features::Controls[nx_gpu::features::Lpac][1],
               nx_gpu::features::CpWords);
        uint64_t ctr;
        __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
        const unsigned line = 4u << ((ctr >> 16) & 15);
        // Same line geometry as the board CDC path. Only clean this CPU's
        // initial writes. A bidirectional queue needs a separate DMA policy.
        const bool clean = line == 64 && gmu::cleanImage(tmp->backing, sizeof(tmp->backing),
            tmp->words, sizeof(tmp->words), line,
            [](uintptr_t address) { __asm__ volatile("dc cvac, %0" :: "r"(address) : "memory"); },
            []() { __asm__ volatile("dsb sy" ::: "memory"); });
        printf("NX769J GPU GMU clean=%u line=%u held=%u mapped=0\n", unsigned(clean), line, unsigned(clean));
        if (clean && pending.hold(*tmp)) return 1;
    }
    IOFreeAligned(tmp, sizeof(Scratch));
    return 0;
#else
    return 0;
#endif
}

// A partial install, live root or unconfirmed retirement pins the image.
extern "C" void nx769j_gpu_release_private(void) {
#ifdef NX769J_STAGE_GMU
    Scratch *tmp = pending.takePrivate();
    if (!tmp) return;
    IOFreeAligned(tmp, sizeof(Scratch));
    printf("NX769J GPU GMU released private=1 mapped=0\n");
#endif
}

extern "C" void nx769j_gpu_survey(unsigned prepare_cx) {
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
#ifdef NX769J_STAGE_GMU
        // The worker can wait many reports between staging and dispatch.
        // Reject a stale private binding before the first CX change.
        unsigned plan = 0;
        if (PE_parse_boot_argn("nx769j-gmu-plan", &plan, sizeof(plan)) &&
            (plan != 1 || !pending.verify(firmware(), physical))) {
            printf("NX769J GPU CX refused: stale GMU image\n");
            return;
        }
#endif
        nx_gpu::Progress p = {};
        const nx_gpu::CxIo bus = {io, change, [](unsigned us) { IODelay(us); }};
        ggp_report after = {};
        const auto result = nx_gpu::prepare(bus, r, after, p);
        printf("NX769J GPU CX status=%u writes=%u wait_us=%u off=%x value=%x mask=%x cx=%x hw=%x ahb=%x vote=%x\n",
               unsigned(result), p.writes, p.waited, p.offset, p.value, after.valid_fields,
               after.cx, after.cx_hw, after.ahb, after.smmu_clock);
        if (result != nx_gpu::Ready) return;
        r = after;
        unsigned opt = 0;
        if (PE_parse_boot_argn("nx769j-gmu-plan", &opt, sizeof(opt)) && opt == 1)
            surveyOwnership(windows, r);
    }
    if (r.stage == GGP_OBSERVED)
        printf("NX769J GPU GR0 scr0=%x id=%x,%x,%x gfsr=%x\n", r.scr0, r.id0, r.id1, r.id2, r.fault);
}
