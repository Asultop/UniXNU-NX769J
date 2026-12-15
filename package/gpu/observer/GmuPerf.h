// SPDX-License-Identifier: BSD-2-Clause-Patent
// Gen7 70900, bin 0. Build the private performance table before sequencing.
#pragma once
#include "GmuDcvs.h"

namespace nx_gpu { namespace perf {
// Both stock AOP command databases use these levels. The survey checks the
// live resources before binding a private image to this profile.
constexpr uint16_t System[] = {0, 16, 64, 128, 192, 256, 320, 384, 416, 480};
constexpr uint16_t Graphics[] = {0, 52, 56, 60, 64, 80, 128, 144, 192, 224, 256, 320, 384, 416, 432};
constexpr unsigned GpuRows = dcvs::Count + 1, GmuRows = 3;
constexpr unsigned Words = 7 + 3 * GpuRows + 2 * GmuRows;
constexpr uint32_t Version = 0x20060001;
struct Table { uint32_t words[Words]; };
static_assert(Words == 58 && sizeof(Table) == 232, "NX769J performance table");

struct Rail {
    const uint16_t *levels;
    unsigned count;
    bool valid() const {
        if (!levels || !count || count > 16 || levels[0]) return false;
        for (unsigned i = 1; i < count; ++i) if (levels[i] <= levels[i-1]) return false;
        return true;
    }
    unsigned ceiling(unsigned demand) const {
        unsigned i = 0;
        while (i < count && levels[i] < demand) ++i;
        return i;
    }
};

template<unsigned N>
constexpr Rail rail(const uint16_t (&levels)[N]) { return {levels, N}; }

// gen7_build_rpmh_tables packs the resolved corner and both ARC indices.
// Reject a missing secondary corner on this board before any publication.
inline bool vote(Rail primary, Rail mx, unsigned demand, uint32_t &word) {
    const auto p = primary.ceiling(demand);
    if (p == primary.count) return false;
    const uint32_t corner = primary.levels[p];
    const auto m = mx.ceiling(corner);
    if (m == mx.count) return false;
    word = (corner << 16) | (m << 8) | p;
    return true;
}

inline bool build(uint32_t version, Rail gfx, Rail cx, Rail mx, Table &out) {
    if (version != Version || !gfx.valid() || !cx.valid() || !mx.valid()) return false;
    Table t = {{(Words << 8) | 0x0f, 0, 1, GpuRows, 3}};
    // The bin has no qcom,cx-level. KGSL uses the sentinel even at idle.
    unsigned at = 5;
    for (unsigned i = 0; i < GpuRows; ++i) {
        const auto *level = i ? &dcvs::Levels[GpuRows - 1 - i] : nullptr;
        if (!vote(gfx, mx, level ? level->gfx : 0, t.words[at])) return false;
        t.words[at + 1] = UINT32_MAX;
        t.words[at + 2] = level ? level->mhz * 1000u : 0;
        at += 3;
    }
    t.words[at++] = GmuRows;
    t.words[at++] = 2;
    // GMU DT qcom,gmu-freq-table plus the idle row. Frequencies are in kHz.
    constexpr uint32_t rates[] = {0, 260000, 625000};
    constexpr uint16_t corners[] = {0, 64, 128};
    for (unsigned i = 0; i < GmuRows; ++i) {
        if (!vote(cx, mx, corners[i], t.words[at])) return false;
        t.words[at + 1] = rates[i];
        at += 2;
    }
    out = t;
    return true;
}
}} // namespace nx_gpu::perf
