// SPDX-License-Identifier: MIT
// Observer for the existing Method 18 pipeline note after the normal ring write.
#pragma once
#include "NativeAdrenoABI.h"

namespace nx_ca_observer {
static_assert(sizeof(NativeAdrenoAbiNote) == 128 && NativeAdrenoNoteWords == 30);
constexpr uint32_t Unknown = UINT32_MAX;

inline bool recognized(const NativeAdrenoAbiNote &n) {
    if (n.kind != NativeAdrenoNotePipeline || n.count != 8) return false;
    const auto *w = n.words;
    if (w[0] != 0x4143584eu || w[1] != 1 || w[2] > 6 || !(w[6] | w[7])) return false;
    for (unsigned i = 8; i < NativeAdrenoNoteWords; ++i) if (w[i]) return false;
    switch (w[3]) {
    case 0: return w[4] < 1024 && w[5] <= 1;
    case 1: case 2: return w[4] == Unknown && w[5] == Unknown;
    case 3: return w[4] < 1024 && w[5] == Unknown;
    default: return false;
    }
}

struct Gate {
    uint32_t emitted;
    bool claim(const NativeAdrenoAbiNote &n, bool presenter) {
        if (!presenter || !recognized(n)) return false;
        return !__atomic_exchange_n(&emitted, 1u, __ATOMIC_RELAXED);
    }
};

inline const char *effective(uint32_t value) {
    return value == 1 ? "on" : value == 0 ? "off" : "unknown";
}
} // namespace nx_ca_observer
