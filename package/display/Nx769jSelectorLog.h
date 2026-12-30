// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

// Keep one success and one failure per selector, even across concurrent
// user clients. Unknown extensions share one overflow bit per result.
struct Nx769jSelectorLog {
    uint64_t seen[2][3];

    bool first(uint32_t selector, bool failed) {
        const unsigned index = selector < 128 ? selector : 128;
        const uint64_t bit = UINT64_C(1) << (index % 64);
        auto *word = &seen[failed ? 1 : 0][index / 64];
        if (__atomic_load_n(word, __ATOMIC_RELAXED) & bit) return false;
        return !(__atomic_fetch_or(word, bit, __ATOMIC_RELAXED) & bit);
    }
};
