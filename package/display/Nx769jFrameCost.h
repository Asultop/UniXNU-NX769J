// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace nx769j_cost {
// The plugin reports cumulative uint32 counters. Durations are microseconds
// and can overlap. No part of this record is a completion or a fence.
struct Report {
    uint64_t sequence;
    uint32_t magic;
    uint32_t metrics[9];
};
static_assert(sizeof(Report) == 48 && __builtin_offsetof(Report, metrics) == 12);

enum class Result { Accepted, Invalid, Busy };

struct Gate {
    static constexpr unsigned limit = 120;
    uint64_t pending = 0, published = 0;
    uint64_t times[limit] = {};
    unsigned cursor = 0, used = 0, updating = 0;

    void issue(uint64_t seq) {
        __atomic_store_n(&pending, seq, __ATOMIC_RELEASE);
    }
    void close(uint64_t seq) {
        // A later WAIT_SWAP can return before the old completion unwinds.
        if (seq) __atomic_compare_exchange_n(&pending, &seq, 0ULL, false,
                                              __ATOMIC_ACQ_REL, __ATOMIC_RELAXED);
    }
    uint64_t latest() const {
        return __atomic_load_n(&published, __ATOMIC_ACQUIRE);
    }
    Result accept(const Report &r, const uint64_t &issued, const uint64_t &timed, uint64_t us) {
        if (!r.sequence || r.magic != 0x4e584331u) return Result::Invalid;
        // Multiple threads in the same task may call this selector. Never
        // block another invocation or hold the diagnostic gate while logging.
        if (__atomic_exchange_n(&updating, 1u, __ATOMIC_ACQUIRE)) return Result::Busy;
        Result result = Result::Busy;
        uint64_t expected = r.sequence;
        if (expected != __atomic_load_n(&issued, __ATOMIC_ACQUIRE) ||
            expected != __atomic_load_n(&timed, __ATOMIC_ACQUIRE)) {
            result = Result::Invalid;
        } else if (expected > latest() && (!used || us >= times[cursor ? cursor - 1 : limit - 1]) &&
                   (used < limit || us - times[cursor] >= 1000000ULL) &&
                   __atomic_compare_exchange_n(&pending, &expected, 0ULL, false,
                                               __ATOMIC_ACQ_REL, __ATOMIC_RELAXED)) {
            times[cursor] = us;
            cursor = (cursor + 1) % limit;
            if (used < limit) ++used;
            __atomic_store_n(&published, r.sequence, __ATOMIC_RELEASE);
            result = Result::Accepted;
        }
        __atomic_store_n(&updating, 0u, __ATOMIC_RELEASE);
        return result;
    }
};
} // namespace nx769j_cost
