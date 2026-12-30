// SPDX-License-Identifier: BSD-2-Clause-Patent
// One PMIC sampler and a read-only observer of the existing SID7/SCPQ pair.
#pragma once
#include "Nx769jAdspOwnership.h"

namespace nx769j_power {
struct AdspSupplyProvider {
    static constexpr uint64_t FreshMs = 1000;
    struct Sample {
        uint64_t generation = 0;
        uint64_t sampledMs = 0;
        unsigned cellMv = 0;
        bool coherent = false;
    };
    void *context = nullptr;
    bool (*read)(void *, Sample &) = nullptr;
    uint64_t (*nowMs)(void *) = nullptr;
    const AdspOwnership *owner = nullptr;
};

// Publish the original observation time and voltage in one word. No
// registration, logging or callback can extend the lifetime of the sample.
class AdspSupplyCache {
    uint64_t latest = 0, newestMs = 0;
public:
    static bool fresh(uint64_t sample, uint64_t nowMs) {
        const uint64_t stamp = sample >> 16;
        const unsigned mv = unsigned(sample & 0xffffu);
        return stamp && nowMs >= stamp && nowMs-stamp < AdspSupplyProvider::FreshMs &&
               mv > 3600 && mv <= 4650;
    }
    uint64_t record(unsigned mv, bool coherent, uint64_t sampledMs, uint64_t nowMs) {
        const bool ordered = sampledMs > newestMs && sampledMs <= nowMs &&
                             sampledMs <= (UINT64_MAX >> 16);
        if (ordered) newestMs = sampledMs;
        uint64_t sample = ordered && coherent && mv <= 4650 ? (sampledMs << 16) | mv : 0;
        if (!fresh(sample,nowMs)) sample = 0;
        __atomic_store_n(&latest,sample,__ATOMIC_RELEASE);
        return sample;
    }
    uint64_t snapshot() const { return __atomic_load_n(&latest,__ATOMIC_ACQUIRE); }
};

// The launch owner keeps the reader, proof and clock alive. The sampler
// never handles the grant or accesses the remote processor. A new owner
// must wait for a subsequent physical sample, even on the same boot.
class AdspSupplyReader {
    const AdspSupplyCache *cache = nullptr;
    const AdspOwnership *owner = nullptr;
    uint64_t (*clock)() = nullptr;
    uint64_t generation = 0, admittedMs = 0;
    bool revoked = false;

    bool held() {
        if (revoked || !owner) return false;
        if (owner->generation() == generation && owner->live() &&
            owner->generation() == generation) return true;
        revoked = true;
        return false;
    }
    static bool read(void *context, AdspSupplyProvider::Sample &out) {
        out = {};
        auto &reader = *static_cast<AdspSupplyReader *>(context);
        if (!reader.held()) return false;
        const auto sample = reader.cache->snapshot();
        const uint64_t stamp = sample >> 16;
        const auto now = reader.clock();
        if (!reader.held() || stamp <= reader.admittedMs ||
            !AdspSupplyCache::fresh(sample,now) || reader.cache->snapshot() != sample) return false;
        out = {reader.generation, stamp, unsigned(sample & 0xffffu), true};
        return true;
    }
    static uint64_t nowMs(void *context) {
        return static_cast<AdspSupplyReader *>(context)->clock();
    }
public:
    AdspSupplyProvider bind(const AdspSupplyCache &observations, const AdspOwnership &grant,
                            uint64_t (*now)()) {
        if (owner || !now || !grant.cold()) return {};
        owner = &grant;
        cache = &observations;
        clock = now;
        generation = grant.generation();
        admittedMs = now();
        if (!generation || !admittedMs || !held()) return {};
        return {this, read, nowMs, owner};
    }
};
} // namespace nx769j_power
