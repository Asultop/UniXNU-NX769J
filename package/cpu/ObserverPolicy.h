// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP policy. Adapted from houji 99beb10 HoujiDvfsPolicy.h and
// HoujiCpuDvfs.inc. NX769J uses three performance domains and a CDC domain.
#pragma once
#include <stdint.h>
#include "Tsens.h"

namespace nx769j_epss {
constexpr unsigned Rows = 40;
struct Table {
    unsigned rows, lowest, highest, boost;
    bool scanned;
    unsigned khz[Rows];
    uint8_t index[Rows];

    bool matches(unsigned id) const {
        // RAM23 on the target phone. A new speed bin needs its own inventory.
        constexpr unsigned counts[] = {18, 29, 31, 32};
        constexpr unsigned min[] = {364800, 499200, 480000, 499200};
        constexpr unsigned max[] = {2265600, 2956800, 3052800, 3148800};
        return id < 4 && scanned && rows == counts[id] && lowest == min[id] && highest == max[id] &&
               boost == (id == 2 ? 3398400u : 0u);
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
    unsigned current, low, quiet, ceiling, votes, last, hints;
    bool started, failed;

    void start(const Table &lut, unsigned request) {
        // The firmware may leave the X4 at a boost row. Never reissue it.
        current = lut.rows - 1;
        for (unsigned i = 0; i < lut.rows; ++i)
            if (lut.index[i] == request) current = i;
        last = request;
        quiet = 5;
        started = true;
    }
    void temperature(const Table &lut, int deciC) {
        // Stay below 75% of the non-boost top during undervoltage bring-up.
        unsigned top = lut.atMost(lut.highest * 3 / 4);
        ceiling = thermal.update(top + 1, deciC);
    }
    unsigned choose(const Table &lut, int busy, bool touch, bool frames) {
        // Samples are 50 ms apart. Only active clusters get interaction
        // headroom, and a missing tick interval cannot cause a promotion.
        unsigned want = current;
        if (busy < 10) {
            if (quiet < 5) ++quiet;
        } else quiet = 0;
        if (busy >= 0 && busy <= 100) {
            want = busy >= 90 ? ceiling : lut.atLeast(lut.khz[current] * unsigned(busy) / 80);
            if (quiet < 5 && (touch || frames)) {
                const unsigned floor = lut.atLeast(lut.highest * 3 / 5);
                if (want < floor) want = floor;
                ++hints;
            }
        }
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
