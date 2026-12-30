// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

// Only the signed-window lease owner calls these methods. After eight
// canceled helpers, space out scheduling attempts until a helper runs.
// The caller verifies both halves locally between probes.
class NxRootCadence {
    unsigned canceled = 0, local = 0, period = 8;
public:
    bool inlineOnly() {
        if (!local) return false;
        --local;
        return true;
    }
    void joined(bool wasCanceled) {
        if (!wasCanceled) {
            canceled = local = 0;
            period = 8;
            return;
        }
        if (canceled < 8) ++canceled;
        if (canceled == 8) {
            local = period - 1;
            if (period < 32) period *= 2;
        }
    }
};
