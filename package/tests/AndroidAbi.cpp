// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host bridge for the Android module differential checks. No hardware access.
#include "../battery/adsp/Battmgr.h"
#include "../cpu/Bcl.h"
#include "../cpu/FanLpg.h"
#include "../gpu/observer/GmuPerf.h"
#include "../gpu/observer/GmuBandwidth.h"
#include "../cpu/ObserverPolicy.h"
#include "../touch/GoodixBus.h"
#include <cstring>

using nx769j_power::Battmgr;
static_assert(Battmgr::Fields == 11 && Battmgr::RequestBytes == 24);

// Each response is supplied separately from the request being checked.
extern "C" int cycle(const uint8_t *responses, uint8_t *requests, int32_t *raw, int32_t *supply) {
    Battmgr b;
    if (!b.connect(1) || !b.begin(1)) return -1;
    for (unsigned i = 0; i < Battmgr::Fields; ++i) {
        if (b.request(1, i, requests + 24*i, 24) != 24) return -2;
        const auto event = b.receive(1, i, responses + 24*i, 24);
        if (event != (i == 10 ? Battmgr::Result::Done : Battmgr::Result::Next)) return -3;
    }
    const auto *s = b.fresh(1, 11);
    if (!s) return 0;
    Battmgr::Supply view{};
    if (!s->supply(11, view) || view.valid != s->valid) return -4;
    std::memcpy(raw, s->value, sizeof(s->value));
    std::memcpy(supply, view.value, sizeof(view.value));
    return int(view.valid);
}

extern "C" int adc(unsigned current, uint8_t byte, int last, int *cached) {
    const auto v = current ? nx769j_bcl::ibat(byte, last) : nx769j_bcl::vbat(byte, last);
    *cached = v.cached;
    return v.value;
}

extern "C" void row(uint32_t word, unsigned first, unsigned alternate, unsigned *out) {
    const auto r = nx769j_epss::decode(word, first, alternate);
    out[0] = r.khz;
    out[1] = r.cores;
    out[2] = r.boost;
}

extern "C" int inventory(unsigned id, const uint32_t *words) {
    const auto table = nx769j_epss::Table::scan([words](unsigned i) { return words[i]; });
    return table.matches(id);
}

extern "C" unsigned epss_registers(uint32_t control, unsigned cores, uint32_t state, unsigned *out) {
    using namespace nx769j_epss;
    if (cores < 1 || cores > 3) return 0;
    out[0] = StateOffset;
    out[1] = ControlOffset;
    out[2] = lutOffset(0);
    out[3] = stateKHz(state);
    const unsigned slots = requestSlots(control, cores);
    for (unsigned i = 0; i < slots; ++i) out[4 + i] = requestOffset(i);
    return slots;
}

extern "C" void prefixes(uint32_t address, uint8_t *out) {
    const auto rd = nx769j_touch::read_prefix(address);
    const auto wr = nx769j_touch::write_prefix(address);
    std::memcpy(out, rd.bytes, sizeof(rd.bytes));
    std::memcpy(out + sizeof(rd.bytes), wr.bytes, sizeof(wr.bytes));
}

// Register offset, update mask and data. The low byte is a direct write.
extern "C" int lpg_fields(unsigned subtype, unsigned bits, unsigned hz, unsigned divider,
                          unsigned exponent, unsigned level, unsigned *out) {
    using namespace nx769j_fan;
    Pwm request{};
    lpg::Registers r{};
    if (!plan(true, level, request) || !lpg::encode({subtype, bits, hz, divider, exponent}, request, r))
        return 0;
    const unsigned fields[] = {
        0x41, lpg::sizeMask(subtype), r.sizeClock, 0x42, 0x67, r.frequency,
        0x45, lpg::highMask(subtype), r.high, 0x44, 0xff, r.low, 0x46, 0x86, r.control,
    };
    std::memcpy(out, fields, sizeof(fields));
    lpg::Snapshot s{};
    return lpg::decode(subtype, r, s) && s.config.bits == bits && s.config.hz == hz &&
           s.config.divider == divider && s.config.exponent == exponent;
}

extern "C" unsigned touch_gpio(unsigned pin) {
    using namespace nx769j_touch;
    switch (pin) {
    case kMiso: case kMosi: case kClk: case kCs: case kIoSupply: case kReset: case kIrq:
        return unsigned(kTlmm + gpioConfig(pin));
    default: return 0;
    }
}

extern "C" int gpu_perf(uint32_t version, const uint16_t *gfx, const uint16_t *cx,
                        const uint16_t *mx, uint32_t *out) {
    nx_gpu::perf::Table t{};
    if (!nx_gpu::perf::build(version, {gfx, 15}, {cx, 10}, {mx, 10}, t)) return 0;
    std::memcpy(out, t.words, sizeof(t.words));
    return nx_gpu::perf::Words;
}

extern "C" int gpu_bus(uint32_t *out) {
    nx_gpu::bandwidth::Table table{};
    nx_gpu::bandwidth::build(table);
    std::memcpy(out, table.words, sizeof(table.words));
    return nx_gpu::bandwidth::Words;
}
