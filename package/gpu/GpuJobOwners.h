// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

#include <stdint.h>

namespace nx769j_gpu {

// Keep repeated probe invocations from displacing the compositor counters.
class GpuJobOwners {
public:
    enum : uint8_t { Backboardd, SpringBoard, VkTest, MtlTest, Count };
    enum Stage { Submitted, Retired, Dropped, StageCount };
    struct Sample { uint32_t count, pid, fence; };

    static const char *name(unsigned owner)
    {
        static constexpr const char *names[] = {"backboardd", "SpringBoard", "vktest", "mtltest"};
        return names[owner];
    }

    static uint8_t classify(const char *process)
    {
        for (uint8_t i = 0; i < Count; ++i) {
            const char *candidate = name(i);
            const char *p = process;
            while (*p && *p == *candidate) { ++p; ++candidate; }
            if (*p == *candidate) return i;
        }
        return Count;
    }

    void note(unsigned owner, Stage stage, int32_t pid, uint32_t fence)
    {
        if (owner >= Count || pid <= 0 || !fence) return;
        Counter &counter = counters_[owner][stage];
        const uint64_t last = (uint64_t(uint32_t(pid)) << 32) | fence;
        __atomic_store_n(&counter.last, last, __ATOMIC_RELAXED);
        __atomic_add_fetch(&counter.count, 1u, __ATOMIC_RELEASE);
    }

    Sample read(unsigned owner, Stage stage) const
    {
        const Counter &counter = counters_[owner][stage];
        const uint32_t count = __atomic_load_n(&counter.count, __ATOMIC_ACQUIRE);
        const uint64_t last = count ? __atomic_load_n(&counter.last, __ATOMIC_RELAXED) : 0;
        return {count, uint32_t(last >> 32), uint32_t(last)};
    }

private:
    struct Counter { uint64_t last; uint32_t count; };
    Counter counters_[Count][StageCount]{};
};

extern GpuJobOwners gJobOwners;

} // namespace nx769j_gpu
