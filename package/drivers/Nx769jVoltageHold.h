// SPDX-License-Identifier: BSD-2-Clause-Patent
// Time qualification for the SID7 voltage estimate. No gauge or charger I/O.
#pragma once
#include <stdint.h>

namespace nx_local_power {
struct VoltageHold {
    // The key monitor schedules one numbered report every five seconds.
    static constexpr uint64_t Period = 5000000000ULL;
    static constexpr uint64_t Minute = 12 * Period;
    uint64_t since, lastStep;
    unsigned target, votes;
    bool stepped;

    void reset() {
        votes = 0;
        stepped = false;
    }

    // The caller supplies strictly increasing timestamps and clears the
    // window on missed polls. Count samples and elapsed time separately.
    unsigned filter(unsigned previous, unsigned requested, unsigned fresh, uint64_t now) {
        if (requested == previous) { reset(); return previous; }
        if (!votes || requested != target) {
            target = requested;
            since = now;
            votes = 1;
            stepped = false;
            return previous;
        }
        if (votes < 12) ++votes;
        if (votes < 12 || now - since < Minute ||
            (stepped && now - lastStep < Period)) return previous;

        // A median can lag one poll behind a rebound. Do not step against
        // the newest reading or accelerate after a delayed callback.
        if (target > previous ? fresh <= previous : fresh >= previous) return previous;
        lastStep = now;
        stepped = true;
        return target < previous ? previous - 1 : previous + 1;
    }
};
}
