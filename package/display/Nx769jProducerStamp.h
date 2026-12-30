// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace nx769j_producer {
// GPU retirement serializes writers. A display reader gets one bounded
// attempt, with no lock, retry or dependency on a pending conversion.
// observed is Mach time at the retirement callback, not a GPU timestamp.
// ticks sums valid 19.2 MHz CP intervals, which can overlap other work.
struct Stamp {
    uint64_t sequence = 0;
    uint64_t observed = 0;
    uint64_t ticks = 0;

    void record(uint64_t now, uint32_t fence, uint32_t latest, uint32_t status,
                uint64_t begin, uint64_t end) {
        if (!now || !fence) return;
        const uint64_t seq = __atomic_load_n(&sequence, __ATOMIC_RELAXED);
        const uint64_t prior = __atomic_load_n(&ticks, __ATOMIC_RELAXED);
        // Preserve the ring freshness and ten-second limit used by Slots.
        // Missing CP data must not hide an observed retirement.
        const uint64_t delta = status == 31 && latest - fence < 64 && begin &&
            end > begin && end - begin <= 192000000ULL ? end - begin : 0;
        if (seq > UINT64_MAX - 2 || prior > UINT64_MAX - delta) return;
        __atomic_store_n(&sequence, seq + 1, __ATOMIC_RELAXED);
        __atomic_thread_fence(__ATOMIC_RELEASE);
        __atomic_store_n(&observed, now, __ATOMIC_RELAXED);
        __atomic_store_n(&ticks, prior + delta, __ATOMIC_RELAXED);
        __atomic_store_n(&sequence, seq + 2, __ATOMIC_RELEASE);
    }

    bool snapshot(uint64_t *when, uint64_t *jobs, uint64_t *elapsed) const {
        if (!when || !jobs || !elapsed || when == jobs || when == elapsed || jobs == elapsed)
            return false;
        const uint64_t seq = __atomic_load_n(&sequence, __ATOMIC_ACQUIRE);
        if (!seq || (seq & 1)) return false;
        const uint64_t time = __atomic_load_n(&observed, __ATOMIC_RELAXED);
        const uint64_t total = __atomic_load_n(&ticks, __ATOMIC_RELAXED);
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
        if (__atomic_load_n(&sequence, __ATOMIC_RELAXED) != seq) return false;
        *when = time;
        *jobs = seq >> 1;
        *elapsed = total;
        return true;
    }
};
} // namespace nx769j_producer
