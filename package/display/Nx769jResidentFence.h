// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace nx769j_resident {

// One AppleCLCD copy worker owns the queue head until it retires. Freeze
// the first known prefix so that later submissions cannot move its target.
struct Producer {
    uint32_t target;
    bool captured;
    bool published;

    template<class Query, class Idle>
    bool ready(Query query, Idle idle) {
        uint32_t submitted = 0, retired = 0, detail[3] = {};
        if (!query(&submitted, &retired, detail)) {
            // Before publication the early boot surface has no GPU writer.
            if (!detail[2]) return !published;
            published = true;
            // The driver's idle proof is withdrawn before the next submit.
            // A failed query or a poisoned ring cannot use that shortcut.
            if (detail[2] != 1 || !idle(&retired) || !retired) return false;
            submitted = retired;
        }
        published = true;
        if (!captured) {
            target = submitted;
            captured = true;
        }
        if (int32_t(retired - target) < 0) return false;
        captured = false;
        return true;
    }
};

} // namespace nx769j_resident
