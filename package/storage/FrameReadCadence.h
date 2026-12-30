// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

// Each full MiB consists of two 512 KiB windows. An even probe interval
// keeps testing the same half after a run of canceled helpers. Alternate
// the phase on each probe, including at the longest interval.
class NxRootCadence {
    unsigned missed = 0, local = 0;
public:
    bool inlineOnly() {
        if (!local) return false;
        --local;
        return true;
    }

    void joined(bool canceled) {
        if (!canceled) {
            missed = local = 0;
            return;
        }
        if (missed < 10) ++missed;
        if (missed >= 8) local = 2 * (missed - 7); // retry after 3, 5 or 7 groups
    }
};
