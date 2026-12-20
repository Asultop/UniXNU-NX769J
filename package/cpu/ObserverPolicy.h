// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP policy. Adapted from houji 99beb10 HoujiDvfsPolicy.h and
// HoujiCpuDvfs.inc. NX769J uses three performance domains and a CDC domain.
#pragma once
#include <stdint.h>
#include "Tsens.h"

namespace nx769j_epss {
constexpr unsigned Rows = 40, XoKHz = 19200;

// Byte offsets from one domain base. The request is a hardware LUT index.
constexpr unsigned StateOffset = 0x20, ControlOffset = 0xb0;
constexpr unsigned lutOffset(unsigned index) { return 0x100 + 4 * index; }
constexpr unsigned requestOffset(unsigned slot = 0) { return 0x320 + 4 * slot; }
constexpr unsigned requestSlots(uint32_t control, unsigned cores) { return (control & 1) ? cores : 1; }
constexpr unsigned stateKHz(uint32_t state) { return (state & 255) * XoKHz; }

// qcom-cpufreq-hw.ko, epss_soc_data. The first hardware row supplies
// max_cc, even for a single CPU. EPSS has no legacy turbo indicator.
struct Row {
    unsigned khz, cores;
    bool xo, boost;
};
inline Row decode(uint32_t word, unsigned maxCores, unsigned alternateKHz = 0) {
    const unsigned cores = (word >> 16) & 7;
    const bool xo = word >> 30;
    return {xo ? (word & 255) * XoKHz : alternateKHz, cores, xo, cores < maxCores};
}

struct Table {
    unsigned rows, lowest, highest, boost, boosts, maxCores;
    bool scanned;
    unsigned khz[Rows];
    uint8_t index[Rows], boostL[Rows];
    uint32_t words[Rows];

    // Keep the raw index across leading alternate-clock entries. XNU lacks
    // their clock provider, so they cannot become request targets.
    template<class Read> static Table scan(Read read) {
        Table t{};
        unsigned previous = 0;
        for (unsigned i = 0; i < Rows; ++i) {
            const uint32_t word = read(i);
            if (word == UINT32_MAX) return {};
            if (!i) t.maxCores = (word >> 16) & 7;
            const auto row = decode(word, t.maxCores);
            if (!row.xo) {
                if (previous) return {};
                continue;
            }
            if (!row.khz || row.khz < previous || row.khz > 3500000) return {};
            if (row.khz == previous) break;
            previous = row.khz;
            t.words[i] = word;
            if (row.boost) {
                t.boost = row.khz;
                t.boostL[t.boosts++] = uint8_t(word);
            } else {
                if (t.boosts) return {};
                if (!t.rows) t.lowest = row.khz;
                t.highest = row.khz;
                t.khz[t.rows] = row.khz;
                t.index[t.rows++] = uint8_t(i);
            }
        }
        t.scanned = t.rows >= 2;
        return t;
    }

    // Only accepted XO entries have a nonzero word. A boost row can be
    // inherited from firmware, but never selected by the governor.
    bool containsRequest(unsigned raw) const {
        return scanned && raw < Rows && words[raw] != 0;
    }

    bool matches(unsigned id) const {
        // Android scaling_available_frequencies in units of 19.2 MHz.
        // The two A720 domains share their first 29 rows.
        static constexpr uint8_t a520[] = {19,24,29,35,41,47,53,59,65,70,76,82,88,94,100,106,112,118};
        static constexpr uint8_t a720[] = {26,32,38,44,50,56,62,67,73,78,84,89,95,100,106,111,
                                           114,117,121,124,127,131,134,137,141,144,148,151,154,157,160,164};
        static constexpr uint8_t x4[] = {25,30,35,41,47,53,59,65,71,77,83,89,95,101,106,110,
                                         113,117,120,124,127,130,133,137,140,143,146,150,153,156,159};
        static constexpr uint8_t turbo[] = {162,166,169,172,174,177};
        constexpr unsigned counts[] = {sizeof(a520), 29, sizeof(x4), sizeof(a720)};
        if (id >= 4 || !scanned || rows != counts[id] || boosts != (id == 2 ? sizeof(turbo) : 0))
            return false;
        const auto *normal = id == 0 ? a520 : id == 2 ? x4 : a720;
        for (unsigned i = 0; i < rows; ++i) if (khz[i] != normal[i] * XoKHz) return false;
        for (unsigned i = 0; i < boosts; ++i) if (boostL[i] != turbo[i]) return false;
        return true;
    }
    unsigned atMost(unsigned limit) const {
        unsigned pos = 0;
        while (pos + 1 < rows && khz[pos + 1] <= limit) ++pos;
        return pos;
    }
    unsigned atLeast(unsigned demand) const {
        unsigned pos = 0;
        while (pos + 1 < rows && khz[pos] < demand) ++pos;
        return pos;
    }
};

struct Policy {
    nx769j_tsens::Limit thermal;
    unsigned current, low, ceiling, votes, last, hints;
    bool conservative, started, failed;

    bool start(const Table &lut, unsigned request) {
        if (!lut.containsRequest(request)) return false;
        // The firmware may leave the X4 at a boost row. Never reissue it.
        current = lut.rows - 1;
        for (unsigned i = 0; i < lut.rows; ++i)
            if (lut.index[i] == request) current = i;
        last = request;
        started = true;
        return true;
    }
    void temperature(const Table &lut, int deciC) {
        // Houji governs the full non-turbo table. Keep the NX769J 75% cap as
        // an explicit bring-up fallback, without making it the default.
        const unsigned rows = conservative ? lut.atMost(lut.highest * 3 / 4) + 1 : lut.rows;
        ceiling = thermal.update(rows, deciC);
    }
    unsigned choose(const Table &lut, int busy, bool touch, bool frames) {
        // Follow houji: 1.25x demand, a 60% hispeed target above 90% busy,
        // a 60% frame floor and the full thermal/supply ceiling for touch.
        unsigned want = current;
        if (busy >= 0 && busy <= 100) {
            want = lut.atLeast(lut.khz[current] * unsigned(busy) / 80);
            const unsigned hispeed = lut.atLeast(lut.highest * 3 / 5);
            if (busy >= 90 && want < hispeed) want = hispeed;
        }
        if (frames) {
            const unsigned floor = lut.atLeast(lut.highest * 3 / 5);
            if (want < floor) want = floor;
        }
        if (touch) want = ceiling;
        if (touch || frames) ++hints;
        if (current > ceiling) {
            low = 0;
            return ceiling;
        }
        if (want < current && ++low < 4) return current;
        low = 0;
        return want > ceiling ? ceiling : want;
    }
};
} // namespace nx769j_epss
