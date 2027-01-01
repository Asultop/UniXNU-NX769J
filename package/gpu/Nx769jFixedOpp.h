// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

namespace nx769j_gpu {
// Z60U RAM32 group 1 uses 575 MHz. The nearest A750 entry in this
// board's SM8650 table is 578 MHz, SVS, 8171875 kB/s (HFI BW index 3).
struct FixedOpp {
    static constexpr unsigned Floor = 1, Render = 6;
    bool blocked = false;
    bool uncertain = false;

    static constexpr bool enabled(unsigned dcvs, unsigned vsync, unsigned mode) {
        return dcvs == 0 && vsync == 60 && mode == 1;
    }
    static constexpr bool matches(unsigned level, unsigned bw) {
        return (level == Floor && bw == 1) || (level == Render && bw == 3);
    }

    // Call under the HFI lock. A lost ACK invalidates the last known
    // pair. Retry only the floor until confirmed, even on the next wake.
    template<class Vote>
    bool update(unsigned level, unsigned bw, bool awake, bool cool, Vote vote) {
        const unsigned target = !blocked && awake && cool ? Render : Floor;
        if (!uncertain && level == target && matches(level, bw)) return true;
        if (vote(target)) {
            uncertain = false;
            return true;
        }
        blocked = true;
        uncertain = target == Floor || !vote(Floor);
        return false;
    }
};
}
