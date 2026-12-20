// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace nx769j_gpu {
// Indices are checked against the board-generated SM8650 HFI table before
// use. The corresponding memory bandwidth is selected by ShengGmuPerfVote.
struct DisplayVote {
    static constexpr unsigned Floor=1, Render=6, Interactive=11;
    static constexpr uint64_t HoldNs=250000000;
    static constexpr uint64_t TouchNs=180000000;
    unsigned current=Floor;
    bool blocked=false;

    template<class Vote>
    bool update(uint64_t waitAgeNs,bool cool,Vote request,uint64_t touchAgeNs=UINT64_MAX) {
        // An accepted HID report can precede the first compositing wait.
        // Consume the same short thermal lease for all non-idle levels.
        const unsigned target=blocked || !cool ? Floor : touchAgeNs<TouchNs ?
                              Interactive : waitAgeNs<HoldNs ? Render : Floor;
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
