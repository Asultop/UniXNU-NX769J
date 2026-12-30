// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "AdaptiveEpss.h"

namespace nx769j_frame {
// The signed scan already has an activity stamp. Use sustained local load
// to select the middle factory tier, independently of the compositor.
// The caller checks the existing 45 C scan gate on every update.
struct ReadDemand {
    unsigned streak[4]{};
    unsigned admitted[4]{};

    void update(Demand &frame, const int *busy, bool eligible) {
        for (unsigned d = 1; d < 4; ++d) {
            if (!eligible || !frame.cool || busy[d] < (streak[d] == 2 ? 45 : 60) || busy[d] > 100) {
                streak[d] = 0;
                continue;
            }
            if (streak[d] < 2) ++streak[d];
            if (streak[d] == 2) {
                frame.ceiling[d] = MidKHz;
                ++admitted[d];
            }
        }
    }
};
} // namespace nx769j_frame
