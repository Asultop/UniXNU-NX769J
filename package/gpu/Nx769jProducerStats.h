// SPDX-License-Identifier: MIT
#pragma once
#include <stdint.h>

namespace nx769j_gpu {
// One writer under the submit lock. Exclude the private conversion queue.
// Capture host spans independently of CP stamps. A retired fence may be
// observed long after the last CP packet, so these durations can overlap.
struct ProducerStats {
    uint64_t issue=0, observed=0, retire=0, gpu=0;
    uint32_t jobs=0, valid=0, bounded=0;

    bool add(bool scoped,uint64_t start,uint64_t submitted,uint64_t seen,uint64_t done,
             uint32_t status,uint32_t fence,uint32_t latest,uint64_t first,uint64_t last) {
        if(!start || submitted<start || seen<submitted || done<seen)return false;
        ++jobs;
        if(scoped)++bounded;
        issue+=submitted-start;
        observed+=seen-submitted;
        retire+=done-seen;
        if(status==31 && fence && latest-fence<64 && first && last>first && last-first<=192000000) {
            const uint64_t us=((last-first)*5+48)/96;
            if(us) {++valid;gpu+=us;}
        }
        return jobs==1 || !(jobs%32);
    }
};
}
