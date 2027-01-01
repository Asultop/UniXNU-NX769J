// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

// Owned by the display work loop. Durations are in microseconds and the
// budget counters are cumulative, so a 34 ms sample crosses three budgets.
struct Nx769jDpuTiming {
    struct Series {
        uint64_t total = 0, peak = 0;
        uint32_t n = 0, over8 = 0, over16 = 0, over33 = 0, atLeast50 = 0;

        void add(uint64_t us) {
            ++n;
            total += us;
            if (us > peak) peak = us;
            over8 += us > 8333;
            over16 += us > 16667;
            over33 += us > 33333;
            atLeast50 += us >= 50000;
        }
        uint64_t average() const { return n ? total / n : 0; }
    };

    Series post{}, gap{};
    uint64_t previousAbs = 0;
    uint32_t idle = 0;
    bool parkOnly = false;

    // A confirmed park can drain a previously timed-out post. Neither that
    // receipt nor the return to the boot framebuffer is a content frame.
    template<class Micros>
    bool confirmed(uint64_t posted, uint64_t receipt, bool content, Micros micros) {
        if (!content || parkOnly || !posted || receipt <= posted || posted < previousAbs ||
            post.n == UINT32_MAX) {
            previousAbs = 0;
            parkOnly = false;
            return false;
        }
        post.add(micros(receipt - posted));
        if (previousAbs) {
            const uint64_t interval = micros(receipt - previousAbs);
            // Long gaps may include inactivity. Report them separately so
            // they cannot skew the active cadence or its budget counts.
            if (interval > 100000) ++idle;
            else gap.add(interval);
        }
        previousAbs = receipt;
        return post.n <= 3 || post.n % 120 == 0;
    }
};
