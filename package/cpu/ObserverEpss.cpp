// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP only. One worker owns all reads, requests and baselines.
// The CDC core shares d0 with CPU0. Its entire window stays read-only.
#include "ObserverPolicy.h"
#include "Bcl.h"
#include "z60u/ZornEpssCap443.h"
#ifndef NX769J_OPP_HOST_TEST
#include <IOKit/IOLib.h>
#include <mach/vm_prot.h>
#include <mach/mach_time.h>
#include <pexpert/pexpert.h>
extern "C" vm_offset_t ml_io_map_with_prot(vm_offset_t, vm_size_t, vm_prot_t);
struct processor;
extern "C" struct processor *cpu_to_processor(int);
extern "C" uint64_t nx769j_cpu_idle_mach(unsigned int);
extern "C" void processor_cpu_load_info(struct processor *, unsigned int [4]);
#endif

extern "C" nx769j_bcl::Current nx769j_bcl_current(uint8_t *out);
extern "C" bool nx769j_bcl_read(unsigned sid, unsigned offset, uint8_t *out);
extern "C" uint32_t nx769j_gop_copy_number(void);
extern "C" uint32_t native_adreno_submit_count(void);
extern "C" unsigned nx769j_opp_cx_ready(void);
extern "C" unsigned nx769j_adsp_power_ready(void);
extern "C" void nx769j_opp_touch(uint64_t now);
extern "C" void nx769j_opp_tick(unsigned ready);
extern "C" void nx769j_opp_report(unsigned ready, unsigned active);
extern "C" void nx769j_kernel_heartbeat(unsigned trip);
extern "C" void nx769j_thermal_sample(int peak, unsigned flags);
extern "C" void nx769j_smp_wake(void) __attribute__((weak));

namespace {
namespace ts = nx769j_tsens;
constexpr unsigned kCpus = 7, kDomains = 4, kRows = nx769j_epss::Rows;
constexpr unsigned kWindow = 0x1000;
constexpr uint64_t kEpss = 0x17d91000;
// Physical 1 (0x100) runs CDC, outside the scheduler. Logical 1 is 0x200.
constexpr unsigned kLogicalDomain[kCpus] = {0, 3, 3, 3, 1, 1, 2};
constexpr unsigned kCores[kDomains] = {2, 2, 1, 3};
using Regs = const volatile uint32_t *;
Regs epss, tm;
volatile uint32_t *performance;
Regs window(unsigned id) {
    return performance && id ? performance + (id - 1) * (kWindow / 4) : epss + id * (kWindow / 4);
}

uint32_t readReg(Regs regs, unsigned offset) {
    const uint32_t value = regs[offset / sizeof(uint32_t)];
#ifndef NX769J_OPP_HOST_TEST
    __asm__ volatile("dmb oshld" ::: "memory");
#endif
    return value;
}

using nx769j_epss::Table;
using nx769j_epss::Policy;
namespace ep = nx769j_epss;
Policy policies[kDomains];
nx769j_bcl::Guard supply;

void monitorSupply(bool report) {
    if (!supply.enabled) return;
    const unsigned before[] = {supply.banks[0].tripped, supply.banks[1].tripped};
    const auto low = supply.lowMv;
    supply.poll(nx769j_bcl_read);
    if (report) {
        printf("NX769J BCL window samples=%u invalid=%u min_mv=%u floor=%u band=%u good=%u\n",
               supply.samples, supply.invalid, supply.minimumMv, supply.floorTicks,
               unsigned(supply.band), supply.good);
        uint8_t raw;
        int ma;
        const auto status = supply.current(nx769j_bcl_current, raw, ma);
        printf("NX769J BCL current sid=7 valid=%u raw=%02x scaled_ma=%d result=%s\n",
               unsigned(status == nx769j_bcl::Current::Valid), unsigned(raw), ma, nx769j_bcl::name(status));
        if (supply.haveAndroidMa && (status == nx769j_bcl::Current::Zero || status == nx769j_bcl::Current::Rejected))
            printf("NX769J BCL mirror sid=7 android_ma=%d cached=%u diagnostic=1\n",
                   supply.lastAndroidMa, unsigned(status == nx769j_bcl::Current::Zero));
        supply.resetWindow();
    }
    if (supply.lowMv && (report || !low))
        printf("NX769J BCL low sid=7 mv=%u samples=4\n", supply.lowMv);
    for (unsigned i = 0; i < 2; ++i) {
        const auto &b = supply.banks[i];
        const unsigned sid = i ? 7 : 1;
        const bool changed = before[i] != b.tripped;
        if (changed || (report && b.tripped))
            printf("NX769J BCL trip sid=%u levels=%u\n", sid, unsigned(b.tripped));
        if (report || changed)
            printf("NX769J BCL sid=%u state=%s rev=%u param=%02x en=%02x irq=%02x raw=%02x mv=%u errors=%u clock=us\n",
                   sid, nx769j_bcl::name(b.state), unsigned(b.major), unsigned(b.param), unsigned(b.enable),
                   unsigned(b.irq), unsigned(b.raw), b.mv, b.faults);
    }
}
Table tables[kDomains];
static_assert(kDomains == ZornEpssCap443::DomainCount, "SM8650 EPSS domains");
bool z60LowerOnly;
bool z60Admitted;

Table scan(Regs regs) {
    return Table::scan([regs](unsigned i) { return readReg(regs, ep::lutOffset(i)); });
}

struct Load {
    struct processor *cpu;
    unsigned work, idle;

    int update(unsigned index) {
        auto current = cpu_to_processor((int)index);
        if (!current) {
            cpu = nullptr;
            return -1;
        }
        unsigned ticks[4] = {}; // processor_cpu_load_info adds to these.
        processor_cpu_load_info(current, ticks);
        unsigned busy = ticks[0] + ticks[1];
        uint64_t delta = busy - work, elapsed = delta + (ticks[2] - idle);
        bool known = current == cpu && elapsed;
        cpu = current;
        work = busy;
        idle = ticks[2];
        // Unsigned subtraction accepts wrap. Ignore a regressing accounting
        // snapshot rather than treating it as a fully busy CPU.
        return known && elapsed < 0x80000000u ? (int)(delta * 100 / elapsed) : -1;
    }
};
Load loads[kCpus];

void domain(unsigned seq, unsigned id, int busy) {
    const auto regs = window(id);
    const uint32_t enable = readReg(regs, 0);
    if (enable == UINT32_MAX || !(enable & 1)) {
        if (performance && id) policies[id].failed = true;
        tables[id] = {};
        printf("NX769J OPP n=%u d=%u unavailable enable=0x%x\n", seq, id, enable);
        return;
    }
    Table &lut = tables[id];
    if (!lut.scanned) {
        lut = scan(regs);
        printf("NX769J LUT d=%u valid=%u rows=%u min=%u max=%u boost=%u boosts=%u max_cc=%u match=%u\n",
               id, (unsigned)lut.scanned, lut.rows, lut.lowest, lut.highest, lut.boost, lut.boosts,
               lut.maxCores, unsigned(lut.matches(id)));
    }
    const uint32_t control = readReg(regs, ep::ControlOffset), state = readReg(regs, ep::StateOffset);
    if (control == UINT32_MAX || state == UINT32_MAX) {
        printf("NX769J OPP n=%u d=%u unavailable state=0x%x ctrl=0x%x\n", seq, id, state, control);
        return;
    }
    const unsigned count = ep::requestSlots(control, kCores[id]);
    int req[3] = {-1, -1, -1};
    for (unsigned slot = 0; slot < count; ++slot) {
        const auto value = readReg(regs, ep::requestOffset(slot));
        if (value < kRows) req[slot] = (int)value;
    }
    printf("NX769J OPP n=%u d=%u khz=%u busy=%d slots=%u req=%d,%d,%d\n",
           seq, id, ep::stateKHz(state), busy, count, req[0], req[1], req[2]);
    if (performance && id) {
        const auto &p = policies[id];
        printf("NX769J DVFS n=%u d=%u khz=%u cap=%u votes=%u hints=%u failed=%u\n", seq, id,
               p.started ? lut.khz[p.current] : 0, p.started ? lut.khz[p.ceiling] : 0,
               p.votes, p.hints, unsigned(p.failed));
    }
}

// Keep processor_cpu_load_info for the long CDC interval. The 50 ms loop
// uses recount directly so it can see activity below one scheduler tick.
struct IdleLoad {
    uint64_t stamp, idle;

    int update(unsigned index) {
        const uint64_t value = nx769j_cpu_idle_mach(index);
        const uint64_t now = mach_absolute_time();
        if (value == UINT64_MAX) {
            stamp = 0;
            return -1;
        }
        const uint64_t elapsed = now - stamp, delta = value - idle;
        const bool valid = stamp && now > stamp && value >= idle && elapsed <= UINT64_MAX / 100;
        stamp = now;
        idle = value;
        if (!valid) return -1;
        // The clock and idle reads can straddle a context switch.
        return delta >= elapsed ? 0 : int((elapsed - delta) * 100 / elapsed);
    }
};
IdleLoad fastLoads[kCpus];
constexpr uint64_t kTouchBoostNs = 1000000000ULL;
constexpr uint64_t kTouchWakeNs = 16000000ULL;
uint64_t touchStart, lastWake, lastFrame, lastSample, lastThermal, lastSupplyReport;
unsigned lastCopy, frameHistory;
unsigned lastSubmits;
uint64_t lastSubmitAt;
int temperature[ts::Groups];
ts::ThermalStop thermalStop;

uint64_t nsSince(uint64_t now, uint64_t then) {
    if (!then || now < then) return UINT64_MAX;
    uint64_t ns;
    absolutetime_to_nanoseconds(now - then, &ns);
    return ns;
}

void stop(unsigned id, const char *why) {
    policies[id].failed = true;
    printf("NX769J DVFS stop d=%u reason=%s\n", id, why);
}

struct FrameRows {
    bool valid;
};
void govern(unsigned id, int busy, bool touch, bool frames, bool updateTemp, FrameRows rows) {
    auto &p = policies[id];
    if (p.failed) return;
    auto &lut = tables[id];
    auto regs = performance + (id - 1) * (kWindow / 4);
    // All three performance domains had a single request slot on RAM23.
    // Do not guess how another firmware assigns per-core requests.
    uint32_t enable = readReg(regs, 0), ctrl = readReg(regs, ep::ControlOffset);
    uint32_t req = readReg(regs, ep::requestOffset());
    if (!rows.valid) return stop(id, "inventory");
    if (enable == UINT32_MAX || !(enable & 1) || (ctrl & 1) || req >= kRows ||
        readReg(regs, ep::StateOffset) == UINT32_MAX) return stop(id, "layout");
    if (!p.started && !p.start(lut, req)) return stop(id, "request");
    if (req != p.last) return stop(id, "external-request");
#ifdef NX769J_PRELINK_EPSS_CAP_KHZ
    // DPSK Frame boot ceiling. Keep domain 0 read-only and never round up.
    const unsigned cap = z60LowerOnly ? ZornEpssCap443::Domains[id].capL * ep::XoKHz :
                                        NX769J_PRELINK_EPSS_CAP_KHZ;
    const unsigned base = lut.atMost(cap);
    if (lut.khz[base] > cap || !lut.containsRequest(req) ||
        readReg(regs, ep::lutOffset(req)) != lut.words[req])
        return stop(id, "inventory");
    if (updateTemp) p.thermal.update(base + 1, temperature[id]);
#else
    if (updateTemp) p.temperature(lut, temperature[id]);
#endif
    // A supply cap is immediate, not subject to load hysteresis. Never
    // overwrite the TSENS controller's state when applying a second limit.
    const unsigned power = lut.atMost(supply.cap(lut.highest));
    p.ceiling = power < p.thermal.row ? power : p.thermal.row;
#ifdef NX769J_PRELINK_EPSS_CAP_KHZ
    if (p.ceiling > base) p.ceiling = base;
#endif
    // NX721JEPSS14 only trims inherited requests above the cap. Never
    // reissue a turbo request or raise a low vote in response to touch.
    unsigned target;
    if (z60LowerOnly) {
        target = p.current < p.ceiling ? p.current : p.ceiling;
    } else if (touch) {
        target = p.ceiling;
        p.low = 0;
        ++p.hints;
    } else {
        target = p.choose(lut, busy, false, frames);
    }
    if (thermalStop.active && target > p.current) target = p.current;
    unsigned raw = lut.index[target];
    if (req == raw) return;
    if (!lut.containsRequest(raw) || readReg(regs, ep::lutOffset(raw)) != lut.words[raw] ||
        readReg(regs, ep::ControlOffset) != ctrl || readReg(regs, ep::requestOffset()) != req)
        return stop(id, "changed");
    regs[ep::requestOffset() / 4] = raw;
#ifndef NX769J_OPP_HOST_TEST
    __asm__ volatile("dsb sy" ::: "memory");
#endif
    if (readReg(regs, ep::requestOffset()) != raw) return stop(id, "readback");
    p.current = target;
    p.last = raw;
    ++p.votes;
}
} // namespace

// Only the EPSS worker reads the mutable sensor and policy arrays. Publish
// a timestamp for the UFS thread. Zero revokes the previous clearance.
static uint64_t adspClearance;
// This timestamp authorizes a short performance vote only on an already
// powered GPU. It never authorizes CX startup or any PMIC write.
static uint64_t gpuRenderSample;
extern "C" bool nx769j_gpu_render_cool(void);
extern "C" bool nx769j_gpu_render_cool(void) {
    const auto stamp=__atomic_load_n(&gpuRenderSample,__ATOMIC_ACQUIRE);
    return stamp && nsSince(mach_absolute_time(),stamp)<=200000000;
}
extern "C" unsigned nx769j_adsp_power_ready(void) {
    const auto stamp = __atomic_load_n(&adspClearance, __ATOMIC_ACQUIRE);
    return nsSince(mach_absolute_time(), stamp) <= 150000000;
}
static bool powerReady(unsigned &domains, unsigned &sensors) {
    for (unsigned i = 1; i < kDomains; ++i)
        if (!policies[i].started || policies[i].failed) domains |= 1u << i;
    for (unsigned i = 0; i < ts::Groups; ++i) {
        int t = temperature[i];
        if (t == ts::Missing || t < 0 || t >= 700) sensors |= 1u << i;
    }
    return performance && supply.ready() && !domains && !sensors;
}
extern "C" unsigned nx769j_opp_cx_ready(void) {
    unsigned domains = 0, sensors = 0;
    const bool stale = nsSince(mach_absolute_time(), lastThermal) > 150000000;
    if (powerReady(domains, sensors) && !stale) return 1;
    printf("NX769J GPU CX blocked map=%u supply=%u mv=%u good=%u trip=%u stale=%u domains=0x%x sensors=0x%x\n",
           unsigned(performance != nullptr), unsigned(supply.ready()), supply.banks[1].mv, supply.good,
           unsigned(supply.tripped()), unsigned(stale), domains, sensors);
    return 0;
}

// Goodix has a single producer. Follow houji by renewing the boost on every
// accepted report. Coalesce only the worker wake to houji's 16 ms cadence.
extern "C" void nx769j_opp_touch(uint64_t now) {
    __atomic_store_n(&touchStart, now, __ATOMIC_RELEASE);
    if (nsSince(now, lastWake) >= kTouchWakeNs) {
        lastWake = now;
#ifdef NX769J_OPP_HOST_TEST
        nx769j_smp_wake();
#else
        if (nx769j_smp_wake) nx769j_smp_wake();
#endif
    }
}

extern "C" void nx769j_opp_tick(unsigned ready) {
    if (!performance) return;
    if (!ready) {
        __atomic_store_n(&adspClearance, 0, __ATOMIC_RELEASE);
        __atomic_store_n(&gpuRenderSample, 0, __ATOMIC_RELEASE);
        for (auto &l : fastLoads) l = {};
        for (unsigned d = 1; d < kDomains; ++d)
            if (!policies[d].failed) stop(d, "topology");
        return;
    }
    const auto now = mach_absolute_time();
    const bool late = lastSample && nsSince(now, lastSample) > 300000000;
    if (late) supply.gap();
    const bool report = nsSince(now, lastSupplyReport) >= 5000000000ULL;
    monitorSupply(report);
    if (report) lastSupplyReport = now;
    lastSample = now;
    const bool sample = nsSince(now, lastThermal) >= 100000000;
    if (sample) {
        unsigned retries = 0;
        const auto elapsedNs = nsSince(now, lastThermal);
        lastThermal = now;
        for (unsigned i = 0; i < ts::Groups; ++i)
            temperature[i] = ts::hottest(i, [](unsigned off) { return readReg(tm, off); }, retries);
        bool valid = true;
        int peak = ts::Missing;
        for (int t : temperature) {
            valid &= t != ts::Missing;
            if (t > peak) peak = t;
        }
        if (z60LowerOnly) {
            const int extra = ts::hottestGroup(ts::Cpuss, [](unsigned off) { return readReg(tm, off); }, retries);
            valid &= extra != ts::Missing;
            if (extra > peak) peak = extra;
        }
        const bool stop = thermalStop.update(peak, valid, late, elapsedNs);
        const bool wasCool=__atomic_load_n(&gpuRenderSample,__ATOMIC_RELAXED)!=0;
        bool cool=valid && !stop && !late && !thermalStop.active &&
                  !supply.tripped() && (!supply.enabled || supply.ready()) &&
                  peak < (wasCool ? 700 : 650);
        for(int t:temperature) if(t<0)cool=false;
        __atomic_store_n(&gpuRenderSample,cool?now:0,__ATOMIC_RELEASE);
        nx769j_thermal_sample(peak, unsigned(stop) | (unsigned(supply.tripped()) << 1) |
            (unsigned(!valid) << 2) | (unsigned(late) << 3));
        if (stop || supply.tripped()) nx769j_kernel_heartbeat(1);
        else if (valid && !late) nx769j_kernel_heartbeat(0);
        if (z60LowerOnly && !z60Admitted && cool) {
            // Compare all four actual tables, including the two additional
            // X4 turbo entries on NX769J. Domain 0 stays read-only for CDC.
            for (unsigned d = 0; d < kDomains; ++d) if (!tables[d].matches(d)) return;
            z60Admitted = true;
            printf("NX769J Z60U EPSS lower-only d0=ro cpu=19 gpu=8 peak=%d\n", peak);
        }
        // An incomplete sample can hide a hot spot anywhere on the die.
        if (!valid || stop || late) {
            for (auto &v : temperature) v = ts::Missing;
        } else if (thermalStop.active) {
            // Include little-core and GPU hot spots in the performance cap.
            for (auto &v : temperature) if (v < peak) v = peak;
        }
    }
    if (z60LowerOnly && !z60Admitted) return;
    const auto copy = nx769j_gop_copy_number();
    frameHistory = late ? 0 : ((frameHistory << 1) | unsigned(copy != lastCopy)) & 15;
    lastCopy = copy;
    if (frameHistory & (frameHistory - 1)) lastFrame = now;
    // Use all Adreno submissions for the 300 ms window. A client can submit before
    // GOP finishes its first copy. Keep the existing per-domain limits.
    const unsigned submits = native_adreno_submit_count();
    if (late) lastSubmitAt = 0;
    else if (submits != lastSubmits) lastSubmitAt = now;
    lastSubmits = submits;
    const bool frames = nsSince(now, lastFrame) < 200000000 ||
                        (lastSubmitAt && nsSince(now, lastSubmitAt) < 300000000);
    const bool touch = nsSince(now, __atomic_load_n(&touchStart, __ATOMIC_ACQUIRE)) < kTouchBoostNs;
    int busy[kDomains] = {-1, -1, -1, -1};
    for (unsigned i = 1; i < kCpus; ++i) {
        if (late) fastLoads[i] = {};
        int b = fastLoads[i].update(i);
        int &peak = busy[kLogicalDomain[i]];
        if (b > peak) peak = b;
    }
    for (unsigned i = 1; i < kDomains; ++i) {
        FrameRows rows{!policies[i].failed && tables[i].matches(i)};
        govern(i, busy[i], touch, frames, sample, rows);
    }
    unsigned domains = 0, sensors = 0;
    const bool clear = !late && powerReady(domains, sensors);
    __atomic_store_n(&adspClearance, clear ? lastThermal : 0, __ATOMIC_RELEASE);
}

extern "C" void nx769j_opp_report(unsigned ready, unsigned active) {
    static unsigned sequence;
    static bool initialized, enabled, epssStarted, control;
    if (!ready) {
        for (auto &load : loads) load = {};
        return;
    }
    if (!initialized) {
        initialized = true;
        unsigned opt = 0;
        enabled = PE_parse_boot_argn("nx769j-opp-ro", &opt, sizeof(opt)) && opt == 1;
        control = !enabled && PE_parse_boot_argn("nx769j-epss", &opt, sizeof(opt)) && opt == 1;
        // Match houji's default of using every non-turbo factory row.
        // nx769j-opp-full=0 retains the explicit 75% bring-up fallback.
        bool full = true;
        opt = 0;
        if (control && PE_parse_boot_argn("nx769j-opp-full", &opt, sizeof(opt)))
            full = opt != 0;
        for (auto &policy : policies) policy.conservative = !full;
        supply.enabled = control && PE_parse_boot_argn("nx769j-bcl", &opt, sizeof(opt)) && opt == 1;
        enabled = enabled || control;
        if (!enabled) return;
#ifdef NX769J_PRELINK_EPSS_CAP_KHZ
        z60LowerOnly = control && PE_parse_boot_argn("nx-z60", &opt, sizeof(opt)) && opt == 1;
        if (!z60LowerOnly) printf("NX769J Frame EPSS cap_khz=%u\n", unsigned(NX769J_PRELINK_EPSS_CAP_KHZ));
        full = false;
#endif
        printf("NX769J OPP governor=%u ceiling=%s touch_ms=1000 wake_ms=16\n",
               unsigned(control), full ? "full" : "conservative");
        tm = reinterpret_cast<Regs>(ml_io_map_with_prot(ts::Base, ts::Banks * ts::Stride, VM_PROT_READ));
    }
    if (!enabled) return;
    // An idle secondary can miss an entire timer or IPI interval. Only
    // EPSS needs that activity check. Never suppress a TSENS report for it.
    ++sequence;
    unsigned retries = 0;
    int temp[ts::Groups];
    for (unsigned i = 0; i < ts::Groups; ++i)
        temp[i] = tm ? ts::hottest(i, [](unsigned off) { return readReg(tm, off); }, retries) : ts::Missing;
    printf("NX769J THERM n=%u deciC=%d,%d,%d,%d gpu=%d retry=%u\n",
           sequence, temp[0], temp[1], temp[2], temp[3], temp[4], retries);

    if (!epssStarted) {
        if (!active || !tm) return;
        epssStarted = true;
        epss = reinterpret_cast<Regs>(ml_io_map_with_prot(kEpss, control ? kWindow : kDomains * kWindow, VM_PROT_READ));
        if (epss && control) {
            performance = reinterpret_cast<volatile uint32_t *>(ml_io_map_with_prot(
                kEpss + kWindow, (kDomains - 1) * kWindow, VM_PROT_READ | VM_PROT_WRITE));
            if (!performance) {
                epss = nullptr;
                printf("NX769J DVFS stop d=0 reason=map\n");
            }
        }
        printf("NX769J OPP mapped epss=%d tm=%d\n", epss != nullptr, tm != nullptr);
    }
    if (epss) {
        int busy[kDomains] = {-1, -1, -1, -1};
        for (unsigned i = 0; i < kCpus; ++i) {
            const int b = loads[i].update(i);
            int &peak = busy[kLogicalDomain[i]];
            if (b > peak) peak = b;
        }
        for (unsigned i = 0; i < kDomains; ++i) domain(sequence, i, busy[i]);
    }
}
