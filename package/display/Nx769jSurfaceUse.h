// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace nx769j_use {

// The read-only state word at +0x18 contains two independent 32-bit
// categories. All writers use one 64-bit CAS to preserve the other half.
inline bool adjust(volatile uint64_t *word, unsigned category, bool up, uint32_t n = 1)
{
    if (!word || category > 1) return false;
    const unsigned shift = 32 * category;
    const uint64_t delta = uint64_t(n) << shift;
    uint64_t old = __atomic_load_n(word, __ATOMIC_ACQUIRE);
    for (;;) {
        const uint32_t count = uint32_t(old >> shift);
        if (up ? count > UINT32_MAX - n : count < n) return false;
        const uint64_t next = up ? old + delta : old - delta;
        if (__atomic_compare_exchange_n(word, &old, next, false,
                                         __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return true;
    }
}

// Protected by the IOSurface client lock until the last reference drops.
// A redundant client decrement must never consume a display or peer hold.
struct Client {
    uint32_t held[2]{};

    bool update(volatile uint64_t *word, unsigned category, bool up)
    {
        if (category > 1) return false;
        if (!up && !held[category]) return true;
        if (!adjust(word, category, up)) return false;
        if (up) ++held[category];
        else --held[category];
        return true;
    }

    void drop(volatile uint64_t *word)
    {
        for (unsigned i = 0; i < 2; ++i)
            if (held[i] && adjust(word, i, false, held[i])) held[i] = 0;
    }
};

// Queue frames are copied by value. Only the copy accepted by finish()
// retires the holds. A rejected push leaves ownership with the caller.
template<unsigned N> struct Frame {
    volatile uint64_t *slots[N]{};

    bool take(unsigned index, volatile uint64_t *word)
    {
        if (index >= N || slots[index] || !adjust(word, 0, true)) return false;
        slots[index] = word;
        return true;
    }

    void drop()
    {
        for (auto &word : slots) {
            if (word) adjust(word, 0, false);
            word = nullptr;
        }
    }
};

} // namespace nx769j_use
