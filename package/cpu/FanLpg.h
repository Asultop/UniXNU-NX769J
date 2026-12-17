// SPDX-License-Identifier: BSD-2-Clause-Patent
// PM8550 SID1 LPG channel 0. Observe the PWM source without routing a GPIO.
#pragma once
#include "Fan.h"

namespace nx769j_fan { namespace lpg {
constexpr unsigned Ppid = 0x1eb;
constexpr uint8_t PwmOnly = 0x0b, HighRes = 0x0c;
struct Config {
    unsigned subtype, bits, hz, divider, exponent;
};
struct Registers {
    uint8_t sizeClock, frequency, high, low, control;
};
// Stable transport data is not necessarily a configured PWM.
struct Raw {
    unsigned subtype;
    Registers regs;
};
struct Snapshot {
    Config config;
    Registers regs;
    unsigned count;
};
enum class Result { Ok, Transport, Unsupported, Changed, Invalid };

// qpnp_lpg_set_pwm_config field order. Only cover the direct PWM path.
constexpr unsigned clocks[] = {1024, 32768, 19200000, 76800000};
constexpr unsigned dividers[] = {1, 3, 5, 6};
inline unsigned sizeMask(unsigned type) { return type == HighRes ? 0x77 : 7; }
inline unsigned highMask(unsigned type) { return type == HighRes ? 0xff : 1; }
inline bool encode(const Config &c, const Pwm &request, Registers &out) {
    out = {};
    const bool high = c.subtype == HighRes;
    if (high ? (c.bits < 8 || c.bits > 15) :
        (c.subtype != PwmOnly || (c.bits != 6 && c.bits != 9))) return false;
    if (!request.periodNs || request.dutyNs > request.periodNs || c.exponent > 7) return false;
    unsigned clk = 0, div = 0;
    const unsigned n = high ? 4 : 3;
    while (clk < n && clocks[clk] != c.hz) ++clk;
    while (div < 4 && dividers[div] != c.divider) ++div;
    if (clk == n || div == 4) return false;
    const unsigned scale = 1u << c.bits;
    const unsigned value = unsigned(uint64_t(request.dutyNs) * scale / request.periodNs);
    const unsigned duty = value < scale ? value : scale - 1;
    const unsigned size = high ? (c.bits - 8) << 4 : (c.bits == 9 ? 4 : 0);
    out = {uint8_t(size | (clk + 1)), uint8_t((div << 5) | c.exponent),
           uint8_t(duty >> 8), uint8_t(duty), uint8_t(request.enabled ? 0x84 : 4)};
    return true;
}

inline bool decode(unsigned type, const Registers &r, Snapshot &out) {
    out = {};
    const bool high = type == HighRes;
    if (!high && type != PwmOnly) return false;
    const unsigned clk = r.sizeClock & (high ? 7 : 3);
    if (!clk || clk > (high ? 4u : 3u)) return false;
    const unsigned bits = high ? 8 + ((r.sizeClock >> 4) & 7) : (r.sizeClock & 4 ? 9 : 6);
    const unsigned count = ((r.high & highMask(type)) << 8) | r.low;
    if (count >= (1u << bits)) return false;
    out = {{type, bits, clocks[clk-1], dividers[(r.frequency >> 5) & 3], unsigned(r.frequency & 7)}, r, count};
    return true;
}

// Check the entire tuple twice. Never infer fan motion or GPIO state from it.
template<class Read> Result sample(Read read, Snapshot &out, Raw *raw = nullptr) {
    out = {};
    if (raw) *raw = {};
    uint8_t type;
    if (!read(5, type)) return Result::Transport;
    if (type != HighRes && type != PwmOnly) return Result::Unsupported;
    auto fetch = [&](Registers &r) {
        return read(0x46, r.control) && read(0x41, r.sizeClock) && read(0x42, r.frequency) &&
               read(0x45, r.high) && read(0x44, r.low);
    };
    Registers a{}, b{};
    if (!fetch(a) || !fetch(b)) return Result::Transport;
    if (a.control != b.control || a.sizeClock != b.sizeClock || a.frequency != b.frequency ||
        a.high != b.high || a.low != b.low) return Result::Changed;
    if (raw) *raw = {type, a};
    if (!decode(type, a, out)) return Result::Invalid;
    return Result::Ok;
}
}} // namespace nx769j_fan::lpg
