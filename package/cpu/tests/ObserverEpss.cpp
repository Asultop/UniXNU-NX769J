// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise the production D94AP observer without XNU or MMIO.
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include "../Bcl.h"
#define NX769J_OPP_HOST_TEST 1
constexpr int VM_PROT_READ = 1, VM_PROT_WRITE = 2;
static uint64_t clockNs = 1000000000;
static uint64_t mach_absolute_time() { return clockNs; }
static void absolutetime_to_nanoseconds(uint64_t t, uint64_t *ns) { *ns = t; }
static unsigned copies;
static unsigned beats, trips;
static unsigned thermalFlags;
extern "C" void nx769j_thermal_sample(int, unsigned flags) { thermalFlags=flags; }
extern "C" void nx769j_kernel_heartbeat(unsigned trip) {
    if (trip) ++trips;
    else ++beats;
}
extern "C" uint32_t nx769j_gop_copy_number(void) { return copies; }
static unsigned gpuSubmits;
extern "C" uint32_t native_adreno_submit_count(void) { return gpuSubmits; }
static bool control, bcl, full = true, fullSpecified;
static unsigned badSid, polls[8], wakes;
extern "C" void nx769j_smp_wake(void) { ++wakes; }
static uint8_t bclRegs[8][256];
static bool currentTimeout;
extern "C" nx769j_bcl::Current nx769j_bcl_current(uint8_t *out) {
    using nx769j_bcl::Current;
    assert(bcl);
    *out = bclRegs[7][0x86]; // Even a stale transport byte must not escape on error.
    if (currentTimeout) return Current::Timeout;
    return badSid == 7 ? Current::Error : Current::Valid;
}
extern "C" bool nx769j_bcl_read(unsigned sid, unsigned offset, uint8_t *value) {
    assert(bcl && (sid == 1 || sid == 7));
    assert(offset == 1 || offset == 14 || offset == 0x46 || offset == 8 || offset == 0x76);
    ++polls[sid];
    if (badSid == sid) return false;
    *value = bclRegs[sid][offset];
    return true;
}
static unsigned maps, reads, option = 1;
static bool failTm;
static uint32_t domains[4096], sensors[3072];
static bool PE_parse_boot_argn(const char *name, unsigned *out, unsigned size) {
    if (!std::strcmp(name, "nx769j-bcl")) {
        *out = bcl;
        return bcl;
    }
    if (!std::strcmp(name, "nx769j-epss")) {
        *out = control;
        return control;
    }
    if (!std::strcmp(name, "nx769j-opp-full")) {
        assert(size == sizeof(*out));
        *out = full ? 1 : 0;
        return fullSpecified;
    }
    assert(!std::strcmp(name, "nx769j-opp-ro") && size == sizeof(*out));
    *out = option;
    return true;
}
static uintptr_t ml_io_map_with_prot(uint64_t base, unsigned size, int prot) {
    if (control && base == 0x17d92000) {
        assert(prot == (VM_PROT_READ | VM_PROT_WRITE) && size == 3*4096);
        ++maps;
        return reinterpret_cast<uintptr_t>(domains + 1024);
    }
    assert(prot == VM_PROT_READ);
    if (control && base == 0x17d91000) {
        assert(size == 4096);
        ++maps;
        return reinterpret_cast<uintptr_t>(domains);
    }
    ++maps;
    if (base == 0x17d91000 && size == sizeof(domains)) return reinterpret_cast<uintptr_t>(domains);
    assert(base == 0x0c228000 && size == sizeof(sensors));
    return failTm ? 0 : reinterpret_cast<uintptr_t>(sensors);
}
struct processor { unsigned ticks[4]; } cpus[7];
static uint64_t idleMach[7];
static uint64_t nx769j_cpu_idle_mach(unsigned cpu) {
    assert(cpu < 7);
    return idleMach[cpu];
}
static processor *cpu_to_processor(int cpu) {
    assert(cpu >= 0 && cpu < 7);
    ++reads;
    return cpus + cpu;
}
static void processor_cpu_load_info(processor *cpu, unsigned ticks[4]) {
    for (unsigned i = 0; i < 4; ++i) {
        assert(!ticks[i]);
        ticks[i] += cpu->ticks[i];
    }
}
#include "../ObserverEpss.cpp"

static void checkGovernor() {
    lastWake = 0;
    touchStart = 0;
    wakes = 0;
    nx769j_opp_touch(clockNs);
    assert(touchStart == clockNs && wakes == 1);
    // A rejected wake window still renews the houji boost window.
    nx769j_opp_touch(clockNs + 7999999);
    assert(touchStart == clockNs + 7999999 && wakes == 1);
    nx769j_opp_touch(clockNs + 16000000);
    assert(touchStart == clockNs + 16000000 && wakes == 2);
    lastWake = 0;
    touchStart = 0;
    // EPSS uses cc < first_cc. cc == 1 alone is insufficient.
    using nx769j_epss::decode;
    assert(!decode(0x40010023, 1).boost && decode(0x40020023, 3).boost);
    assert(decode(0x000300ff, 3, 300000).khz == 300000);
    for (unsigned raw = 0; raw < 256; ++raw) {
        const auto i = nx769j_bcl::ibat(uint8_t(raw), 123);
        const auto v = nx769j_bcl::vbat(uint8_t(raw), 456);
        assert(i.cached == !raw && v.cached == (raw == 127));
        assert(i.value == (raw ? (raw < 128 ? int(raw) : int(raw)-256) * 10 * 93753 / 10000 : 123));
        assert(v.value == (raw == 127 ? 456 : int(raw)*49827/1000));
    }
    IdleLoad sample = {};
    assert(sample.update(0) == -1);
    clockNs += 50000000;
    idleMach[0] = 36500000;
    assert(sample.update(0) == 27);
    idleMach[0] = UINT64_MAX;
    assert(sample.update(0) == -1);
    idleMach[0] = 0;
    assert(sample.update(0) == -1);
    clockNs += 50000000;
    idleMach[0] += 50000001;
    assert(sample.update(0) == 0);
    clockNs += 50000000;
    idleMach[0] = 5;
    assert(sample.update(0) == -1);
    option = 0;
    control = true;
    for (auto &word : sensors) word = (1u << 21) | 425;
    for (unsigned d = 0; d < 4; ++d) {
        auto regs = domains + 1024 * d;
        regs[0] = 1;
        // Android sysfs lists, with a synthetic leading alternate source.
        constexpr unsigned n[] = {18, 29, 31, 32};
        constexpr unsigned l[4][37] = {
            {19,24,29,35,41,47,53,59,65,70,76,82,88,94,100,106,112,118},
            {26,32,38,44,50,56,62,67,73,78,84,89,95,100,106,111,114,117,121,124,127,131,134,137,141,144,148,151,154},
            {25,30,35,41,47,53,59,65,71,77,83,89,95,101,106,110,113,117,120,124,127,130,133,137,140,143,146,150,153,156,159,
             162,166,169,172,174,177},
            {26,32,38,44,50,56,62,67,73,78,84,89,95,100,106,111,114,117,121,124,127,131,134,137,141,144,148,151,154,157,160,164},
        };
        const unsigned total = n[d] + (d == 2 ? 6 : 0);
        auto lut = regs + 0x100/4;
        lut[0] = 3u << 16;
        for (unsigned i = 0; i < total; ++i)
            lut[1+i] = (i < n[d] ? 0x40030000 : 0x40020000) | l[d][i];
        lut[total+1] = lut[total];
        const auto original = scan(regs);
        assert(original.matches(d) && original.index[0] == 1 && original.rows == n[d]);
        ++lut[3]; // Same endpoints and count, different interior rate.
        assert(!scan(regs).matches(d));
        --lut[3];
        if (d == 2) {
            assert(original.boosts == 6);
            ++lut[32];
            assert(!scan(regs).matches(d));
            --lut[32];
        }
        regs[0x320/4] = d == 2 ? 36 : n[d];
    }
    nx769j_opp_report(1, 0);
    assert(!performance);
    nx769j_opp_report(1, 1);
    assert(maps == 3 && performance && !nx769j_opp_cx_ready());
    auto tick = [](unsigned active) {
        clockNs += 50000000;
        for (unsigned c = 0; c < 7; ++c) if (!(active & (1u << c))) idleMach[c] += 50000000;
        nx769j_opp_tick(1);
    };
    if (bcl) {
        using namespace nx769j_bcl;
        auto &a = supply.banks[0];
        auto &b = supply.banks[1];
        for (unsigned i = 1; i <= 7; i += 6) {
            bclRegs[i][1] = 4;
            bclRegs[i][14] = i == 1 ? 0x30 : 0x47;
            bclRegs[i][0x46] = 0x80;
            bclRegs[i][0x76] = 80;
        }
        tick(0xff);
        assert(a.state == NoAdc && !a.mv && polls[1] == 4 && b.state == Valid && b.mv == 3986);
        assert(!nx769j_opp_cx_ready());
        for (unsigned i = 1; i < 4; ++i) assert(tables[i].khz[policies[i].current] <= tables[i].highest / 2);
        for (unsigned i = 1; i < 8; ++i) tick(0xff);
        assert(nx769j_opp_cx_ready() && nx769j_adsp_power_ready());
        clockNs += 151000000;
        assert(!nx769j_adsp_power_ready());
        tick(0xff);
        assert(nx769j_adsp_power_ready());
        uint8_t raw;
        int ma;
        auto &adc = bclRegs[7][0x86];
        const auto sample = [&]() { return supply.current(nx769j_bcl_current, raw, ma); };
        assert(sample() == Current::Zero && !ma && !raw);
        adc = 0x10;
        assert(sample() == Current::Valid && ma == 1500);
        adc = 0xf0;
        assert(sample() == Current::Valid && ma == -1500);
        adc = 0x80;
        assert(sample() == Current::Valid && ma == -12000);
        adc = 0xff;
        assert(sample() == Current::Rejected && raw == 255 && !ma);
        assert(supply.haveAndroidMa && supply.lastAndroidMa == -93);
        adc = 0;
        assert(sample() == Current::Zero && ma == 0 && supply.lastAndroidMa == -93);
        adc = 0x10;
        currentTimeout = true;
        assert(sample() == Current::Timeout && !ma && !raw);
        currentTimeout = false;
        badSid = 7;
        assert(sample() == Current::Error && !ma && !raw);
        assert(supply.lastAndroidMa == -93);
        Guard idle{};
        assert(idle.current(nx769j_bcl_current, raw, ma) == Current::Skipped && !ma && !raw);
        badSid = 0;
        assert(nx769j_adsp_power_ready() && !b.faults);
        // Replay the RAM38 descent under sustained load and frame hints.
        auto voltage = [&](unsigned raw, unsigned count, Band expected) {
            bclRegs[7][0x76] = uint8_t(raw);
            for (unsigned n = 0; n < count; ++n) {
                ++copies;
                tick(0xff);
                assert(supply.band == expected);
                for (unsigned d = 1; d < 4; ++d) {
                    const auto &p = policies[d];
                    const auto &lut = tables[d];
                    const unsigned supplyRow = lut.atMost(supply.cap(lut.highest));
                    const unsigned ceiling = supplyRow < p.thermal.row ? supplyRow : p.thermal.row;
                    assert(!p.failed && p.ceiling == ceiling && p.current <= p.ceiling);
                    assert(domains[d * 1024 + 0x320/4] == lut.index[p.current]);
                }
                assert(domains[0x320/4] == 18);
                assert(bool(nx769j_adsp_power_ready()) == (expected == Normal));
            }
        };
        supply.resetWindow();
        voltage(72, 1, Half);     // 3587
        voltage(70, 1, Third);    // 3487
        voltage(69, 1, Third);    // 3438
        voltage(67, 1, Minimum);  // 3338, before any 3300 mV stop
        assert(!supply.low && !supply.tripped() && !nx769j_opp_cx_ready());
        voltage(69, 8, Minimum);  // Below the first recovery threshold
        voltage(70, 7, Minimum);
        assert(supply.samples == 19 && supply.minimumMv == 3338 && supply.floorTicks == 16);
        voltage(70, 1, Third);
        voltage(71, 8, Third);    // 3537 cannot lift the second limit
        voltage(72, 7, Third);
        voltage(72, 1, Half);
        voltage(73, 7, Half);
        voltage(73, 1, Normal);
        assert(nx769j_opp_cx_ready());
        bclRegs[7][0x76] = 0x7f;
        tick(0xff);
        assert(!nx769j_opp_cx_ready() && !nx769j_adsp_power_ready() && b.state == NoSample && !b.mv);
        assert(supply.band == Minimum && supply.invalid == 1 && !policies[2].current);
        voltage(80, 7, Minimum);
        supply.gap();
        voltage(80, 7, Minimum);
        voltage(80, 1, Normal);
        bclRegs[7][0x76] = 66; // 3288 mV
        for (unsigned i = 0; i < 3; ++i) tick(0xff);
        assert(supply.low == 3 && !supply.lowMv && !policies[2].current);
        bclRegs[7][0x76] = 80;
        tick(0xff);
        assert(!supply.low && !supply.tripped());
        bclRegs[7][0x76] = 65;
        for (unsigned i = 0; i < 4; ++i) tick(0xff);
        bclRegs[7][0x76] = 80;
        tick(0xff);
        supply.gap();
        voltage(80, 8, Minimum);
        assert(supply.lowMv == 3238 && !policies[2].current && !nx769j_opp_cx_ready());
        supply = {}; supply.enabled = true;
        badSid = 1;
        tick(0xff);
        assert(a.state == Error && !a.mv && !a.tripped);
        badSid = 0;
        unsigned count = polls[1];
        for (unsigned i = 0; i < 19; ++i) tick(0xff);
        assert(polls[1] == count && b.state == Valid && supply.band == Minimum && !supply.good);
        bclRegs[1][0x46] = 0;
        bclRegs[1][8] = 7;
        tick(0xff);
        assert(a.state == Disabled && !a.tripped);
        bclRegs[7][8] = 0xff;
        tick(0xff);
        assert(b.state == Error && !b.tripped);
        bclRegs[7][8] = 0x82;
        for (unsigned i = 0; i < 20; ++i) tick(0xff);
        assert(b.state == Alarm && b.tripped == 2);
        bclRegs[7][8] = 0;
        tick(0xff);
        assert(b.state == Valid && !nx769j_opp_cx_ready());
        for (unsigned i = 1; i < 4; ++i) assert(!policies[i].current && !policies[i].failed);
        assert(domains[0x320/4] == 18);
        return;
    }
    tick(0);
    assert(beats == 1 && !trips);
    // EPSS alone can govern the CPU but cannot grant GPU or ADSP power.
    assert(!nx769j_opp_cx_ready() && !nx769j_adsp_power_ready());
    if (full) {
        assert(nx769j_gpu_render_cool());
        clockNs += 200000001;
        assert(!nx769j_gpu_render_cool());
        clockNs -= 200000001;
        for (unsigned d = 1; d < 4; ++d) {
            const auto &p = policies[d];
            const auto &lut = tables[d];
            assert(!p.failed && p.current == lut.rows - 1 && p.ceiling == lut.rows - 1);
        }
        auto gpuSample = [&](int t) {
            // Bank 2, GPU channel 1. Keep the CPU thermals unchanged.
            sensors[2*1024+0xa0/4+1] = t < 0 ? 0 : (1u << 21) | unsigned(t);
            clockNs += 100000001;
            nx769j_opp_tick(1);
            return nx769j_gpu_render_cool();
        };
        assert(gpuSample(699));
        assert(!gpuSample(700));
        assert(!gpuSample(650));
        assert(gpuSample(649));
        assert(!gpuSample(-1));
        assert(!gpuSample(680));
        assert(gpuSample(420));
        for (unsigned i=0;i<8*40;++i) assert(gpuSample(420));
        for (auto &word : sensors) word = (1u << 21) | 850;
        clockNs += 100000001;
        nx769j_opp_tick(1);
        assert(!trips && !thermalFlags && !nx769j_gpu_render_cool());
        for (unsigned d = 1; d < 4; ++d) assert(policies[d].ceiling == tables[d].rows - 1);
        clockNs += 100000001;
        nx769j_opp_tick(1);
        assert(!trips);
        for (unsigned d = 1; d < 4; ++d) assert(policies[d].ceiling < tables[d].rows - 1);
        for (unsigned i = 0; i < 9; ++i) {
            clockNs += 100000001;
            nx769j_opp_tick(1);
        }
        assert(trips == 1 && thermalFlags == 1);
        return;
    }
    const int gpu = temperature[4];
    temperature[4] = 700;
    assert(!nx769j_opp_cx_ready());
    temperature[4] = gpu;
    clockNs += 150000001;
    assert(!nx769j_opp_cx_ready());
    clockNs -= 150000001;
    for (unsigned d = 1; d < 4; ++d) {
        auto &p = policies[d]; auto &lut = tables[d];
        assert(!p.failed && p.votes == 1 && p.current == p.ceiling);
        assert(lut.khz[p.current] <= lut.highest * 3 / 4 && p.current > 1);
        assert(domains[d * 1024 + 0x320/4] == p.current + 1);
    }
    for (int i = 0; i < 4; ++i) tick(0);
    for (unsigned d = 1; d < 4; ++d) assert(policies[d].current == 0);
    tick(1u << 6);
    assert(policies[2].current == tables[2].atLeast(tables[2].highest * 3 / 5));
    assert(policies[2].current < policies[2].ceiling && policies[3].current == 0);
    const unsigned wakesBeforeDrag = wakes;
    nx769j_opp_touch(clockNs);
    for (int i = 0; i < 6; ++i) {
        clockNs += 50000000;
        tick(0);
        nx769j_opp_touch(clockNs);
        assert(touchStart == clockNs);
    }
    for (unsigned d = 1; d < 4; ++d) {
        assert(policies[d].hints && policies[d].current == policies[d].ceiling);
        assert(!policies[d].failed);
    }
    assert(wakes == wakesBeforeDrag + 7);
    ++copies; tick(1u << 3); ++copies; tick(0);
    assert(policies[3].hints);
    // The houji boost lasts one second after the final accepted report.
    for (int i = 0; i < 21; ++i) tick(0);
    const unsigned hints = policies[3].hints, otherHints = policies[1].hints;
    ++gpuSubmits;
    tick(1u << 3);
    assert(lastSubmitAt == clockNs && policies[3].hints == hints + 1);
    assert(policies[1].hints == otherHints + 1);
    for (int i = 0; i < 6; ++i) tick(0);
    const unsigned expired = policies[3].hints;
    tick(1u << 3);
    assert(policies[3].hints == expired);
    sensors[1024 + 0xa0/4 + 2] = 0;
    const unsigned before = beats;
    tick(0xff); tick(0xff);
    assert(beats == before && !trips);
    assert(!nx769j_opp_cx_ready());
    for (unsigned d = 1; d < 4; ++d) assert(policies[d].current == 0);
    sensors[1024 + 0xa0/4 + 2] = (1u << 21) | 420;
    tick(0xff); tick(0xff);
    assert(!policies[2].current);
    domains[1024 + 0xb0/4] = 1;
    domains[2048 + 0x320/4] = 8;
    tick(0xff);
    assert(policies[1].failed && policies[2].failed && !policies[3].failed);
    sensors[1024 + 0xa0/4 + 2] = (1u << 21) | 849;
    tick(0xff); tick(0xff);
    assert(!trips && beats > before);
    sensors[1024 + 0xa0/4 + 2] = (1u << 21) | 900;
    tick(0xff); tick(0xff);
    assert(trips == 1);
    nx769j_opp_tick(0);
    assert(policies[3].failed && domains[0x320/4] == 18 && domains[2048 + 0x320/4] == 8);
}

int main(int argc, char **argv) {
    const bool fullRun = argc > 1 && !std::strcmp(argv[1], "full");
    const bool conservativeRun = argc > 1 && !std::strcmp(argv[1], "conservative");
    bcl = argc > 1 && !std::strcmp(argv[1], "bcl");
    fullSpecified = conservativeRun || (argc > 1 && !std::strcmp(argv[1], "control"));
    if (fullSpecified) full = false;
    if (bcl || fullRun || fullSpecified || (argc > 1 && !std::strcmp(argv[1], "control"))) {
        checkGovernor();
        return 0;
    }
    if (argc > 1 && !std::strcmp(argv[1], "off")) option = 0;
    failTm = argc > 1 && !std::strcmp(argv[1], "no-tm");
    for (unsigned d = 0; d < 4; ++d) {
        auto regs = domains + d * 1024;
        regs[0] = 1;
        regs[0x20/4] = 50 + d;
        regs[0xb0/4] = d != 0;
        auto lut = regs + 0x100/4;
        lut[0] = 2u << 16;
        lut[1] = 0x40020020;
        lut[2] = 0x40020050;
        lut[3] = lut[4] = 0x40010060;
        regs[0x320/4] = 2;
        regs[0x324/4] = 1;
        regs[0x328/4] = 42;
    }
    for (auto &word : sensors) word = (1u << 21) | 428;
    sensors[2 * 1024 + 0xa0/4 + 4] = 0;
    uint32_t original[4096];
    std::memcpy(original, domains, sizeof(domains));
    nx769j_opp_report(0, 1);
    assert(!reads && !maps);
    nx769j_opp_report(1, 0);
    assert(!reads && maps == option && !epss);
    assert(bool(tm) == (option && !failTm));
    nx769j_opp_report(1, 1);
    if (!option) return reads || maps;
    if (failTm) return reads || maps != 1;
    assert(maps == 2 && reads == 7);
    for (auto &t : tables) assert(t.scanned && t.rows == 2 && t.lowest == 614400 &&
                                  t.highest == 1536000 && t.boost == 1843200);
    for (unsigned i = 0; i < 7; ++i) {
        cpus[i].ticks[0] = i * 10;
        cpus[i].ticks[2] = 100 - i * 10;
    }
    nx769j_opp_report(1, 0);
    assert(maps == 2 && reads == 14 && !std::memcmp(original, domains, sizeof(domains)));
    nx769j_opp_report(0, 0);
    assert(reads == 14);
    for (auto &l : loads) assert(!l.cpu);
    domains[0] = 0;
    domains[1024] = UINT32_MAX;
    nx769j_opp_report(1, 1);
    assert(!tables[0].scanned && !tables[1].scanned);
    domains[0x100/4 + 2] = 0x40020008;
    assert(!scan(domains).scanned);
    domains[0x100/4 + 2] = UINT32_MAX;
    assert(!scan(domains).scanned);
    Load l = {};
    cpus[0].ticks[0] = 0xfffffff0;
    assert(l.update(0) == -1);
    assert(l.update(0) == -1);
    cpus[0].ticks[0] = 0x10;
    cpus[0].ticks[2] += 32;
    assert(l.update(0) == 50);
}
