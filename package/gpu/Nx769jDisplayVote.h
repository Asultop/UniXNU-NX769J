// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace nx769j_gpu {
// Indices are checked against the board-generated SM8650 HFI table before
// use. The corresponding memory bandwidth is selected by ShengGmuPerfVote.
struct DisplayVote {
    static constexpr unsigned Floor=1, Render=6;
    static constexpr uint64_t HoldNs=250000000;
    unsigned current=Floor;
    bool blocked=false;

    template<class Vote>
    bool update(uint64_t waitAgeNs,bool cool,Vote request) {
        const unsigned target=!blocked && cool && waitAgeNs<HoldNs?Render:Floor;
        if(current==target)return true;
        if(request(target)) {
            current=target;
            return true;
        }
        // Do not keep requesting a rejected performance level. If the
        // acknowledgement was lost even the current level is uncertain.
        blocked=true;
        current=0;
        if(target!=Floor && request(Floor))current=Floor;
        return false;
    }
};
}
