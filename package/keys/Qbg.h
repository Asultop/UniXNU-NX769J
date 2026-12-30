// SPDX-License-Identifier: BSD-2-Clause-Patent
// PM8550B QBG power-on samples. See docs/official-battery-sources.md.
#pragma once
#include <stdint.h>

namespace nx769j_qbg {
constexpr unsigned Ppid = 0x74f;
constexpr uint16_t Id = 0x050d; // TYPE and SUBTYPE in SPMI byte order
constexpr unsigned Type = 4, Ocv0 = 0x80, Ocv1 = 0x82, Ibat = 0xc4, Ibat2 = 0xc6;
constexpr unsigned Mode = 0x44;
constexpr bool allowed(unsigned reg) {
    return reg == Type || reg == Ocv0 || reg == Ocv1 || reg == Ibat || reg == Ibat2;
}
// Firmware floors low voltages at 3000 mV for its charging decisions.
// Preserve the actual reading here. Both channels are historical.
constexpr int millivolts(uint16_t raw) {
    return !raw || (raw & 0x8000) ? -1 : int((uint64_t(raw) * 194637) / 1000000);
}

enum Status : unsigned { Ok, Transport, Identity, Changed };
// A torn pair can be sampled again on the next scheduled tick.
constexpr bool park(Status s) { return s == Transport || s == Identity; }
struct Sample {
    uint16_t ocv[2], ibat, ibat2;
    uint8_t mode;
    bool secondPresent() const { return ibat2 != 0x8000; }
};

// Revalidate the peripheral on each sample. Only stable pairs are returned.
// Current is raw and may change independently of the open-circuit samples.
template<class Read, class ModeRead> Status sample(Read read, ModeRead mode, Sample &out) {
    out = {};
    uint16_t id, a, b, current, other;
    uint8_t firstMode, lastMode;
    if (!read(Type, id)) return Transport;
    if (id != Id) return Identity;
    // Follow both PMQBG getters. The 0x8000 sentinel applies only to IBAT2.
    // No hardware latch is known. These two words are consecutive observations.
    if (!read(Ocv0, a) || !read(Ocv1, b) || !mode(firstMode) ||
        !read(Ibat, current) || !read(Ibat2, other) || !mode(lastMode)) return Transport;
    uint16_t second[3];
    if (!read(Ocv0, second[0]) || !read(Ocv1, second[1]) || !read(Type, second[2])) return Transport;
    if (second[2] != Id) return Identity;
    if (firstMode != lastMode || second[0] != a || second[1] != b) return Changed;
    out = {{a, b}, current, other, firstMode};
    return Ok;
}
} // namespace nx769j_qbg
