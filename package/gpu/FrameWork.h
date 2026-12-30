// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "FrameBandwidth.h"

namespace nx769j_frame {
// The GMU polls every 8 ms. A fixed 4 ms cutoff treats identical work
// differently depending on which poll sees it. Compare busy time to the
// elapsed retirement interval, with the existing supply and heat limits.
struct WorkBandwidth : Bandwidth {
    uint64_t priorTicks = 0, priorNs = 0;
    unsigned intervals = 0, qualified = 0, gaps = 0;

    bool demand(unsigned target, unsigned mv, int peak, uint64_t now,
                uint64_t stamp, uint64_t completed, uint64_t ticks) {
        if (target != Vote::Render || peak <= 0 || peak >= 550 || mv <= 3650 ||
            mv > 4650 || !stamp || stamp > now || now - stamp >= 32000000 ||
            !completed || !ticks) {
            previous = total = jobs = lastBusy = priorTicks = priorNs = 0;
            return false;
        }
        if (stamp != previous || completed != jobs || ticks != total) {
            const uint64_t elapsed = stamp - previous, delta = ticks - total;
            if (!previous || stamp <= previous || elapsed >= 32000000 ||
                completed <= jobs || ticks <= total || delta > 614400) {
                if (previous) ++gaps;
                priorTicks = priorNs = lastBusy = 0;
            } else {
                ++intervals;
                // Clamp batched completions to one ring's elapsed time.
                // 19.2 MHz gives 96 ticks per 5000 ns. Require >=25% over
                // two intervals, >=4 ms total and >=1 ms in each.
                const uint64_t capacity = elapsed * 96 / 5000;
                const uint64_t busy = delta < capacity ? delta : capacity;
                const uint64_t sum = priorTicks + busy;
                if (priorTicks >= 19200 && busy >= 19200 && sum >= 76800 &&
                    sum * 5000 >= (priorNs + elapsed) * 24) {
                    lastBusy = stamp;
                    ++qualified;
                }
                priorTicks = busy;
                priorNs = elapsed;
            }
            previous = stamp;
            jobs = completed;
            total = ticks;
        }
        return lastBusy && now >= lastBusy && now - lastBusy < 64000000;
    }
};
} // namespace nx769j_frame
