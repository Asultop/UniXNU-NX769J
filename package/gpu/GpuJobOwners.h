// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

#include <stdint.h>

namespace nx769j_gpu {

extern "C" void nx769j_smp_wake(void) __attribute__((weak));

// Keep repeated probe invocations from displacing the compositor counters.
class GpuJobOwners {
public:
    static constexpr unsigned ProcessNameBytes = 64;
    enum : uint8_t {
        Backboardd, SpringBoard, Preferences, WidgetDefault, WidgetHome, Weather, WeatherWidget,
        CalendarWidget, Poster, Unknown, VkTest, MtlTest, Count
    };
    enum Stage { Submitted, Retired, Dropped, StageCount };
    struct Sample { uint32_t count, pid, fence; };

    static const char *name(unsigned owner)
    {
        static constexpr const char *names[] = {
            "backboardd", "SpringBoard", "Preferences", "WidgetRenderer_Default",
            "WidgetRenderer_Home", "Weather", "WeatherWidget", "CalendarWidget", "Poster", "unknown",
            "vktest", "mtltest"
        };
        return owner < Count ? names[owner] : "unknown";
    }

    static uint8_t classify(const char *process)
    {
        if (!process || !*process) return Count;
        for (uint8_t i = 0; i < Count; ++i) {
            if (exactName(process, name(i))) return i;
        }
        // Keep the existing CDC label for the full 24A446 executable name.
        if (exactName(process, "CalendarWidgetExtension")) return CalendarWidget;
        // PosterBoard hosts several poster extensions whose names all carry "Poster".
        for (const char *start = process; *start; ++start) {
            static constexpr char word[] = "Poster";
            const char *a = start;
            const char *b = word;
            while (*a && *b && *a == *b) { ++a; ++b; }
            if (!*b) return Poster;
        }
        return Unknown;
    }

    // The driver returns a client before IOKit completes IOServiceOpen.
    // Property reads, driver returns and accepted jobs are separate observations.
    struct Discovery {
        uint32_t nameReads, classReads, pluginRequests, pluginCreated, otherRequests;
        uint32_t lastPluginStatus, lastOtherType;
    };

    void property(unsigned owner, bool className)
    {
        if (owner >= Count) return;
        auto &row = discovery_[owner];
        __atomic_add_fetch(className ? &row.classReads : &row.nameReads, 1u, __ATOMIC_RELAXED);
    }

    void driverReturn(unsigned owner, uint32_t type, uint32_t status, bool hasClient)
    {
        if (owner >= Count) return;
        auto &row = discovery_[owner];
        if (type != 0x4147) { // NativeAdrenoPluginOpenType in the pinned driver.
            __atomic_store_n(&row.lastOtherType, type, __ATOMIC_RELAXED);
            __atomic_add_fetch(&row.otherRequests, 1u, __ATOMIC_RELEASE);
            return;
        }
        __atomic_store_n(&row.lastPluginStatus, status, __ATOMIC_RELAXED);
        if (!status && hasClient) __atomic_add_fetch(&row.pluginCreated, 1u, __ATOMIC_RELAXED);
        __atomic_add_fetch(&row.pluginRequests, 1u, __ATOMIC_RELEASE);
    }

    Discovery discovery(unsigned owner) const
    {
        const auto &row = discovery_[owner];
        return {__atomic_load_n(&row.nameReads, __ATOMIC_RELAXED),
                __atomic_load_n(&row.classReads, __ATOMIC_RELAXED),
                __atomic_load_n(&row.pluginRequests, __ATOMIC_ACQUIRE),
                __atomic_load_n(&row.pluginCreated, __ATOMIC_RELAXED),
                __atomic_load_n(&row.otherRequests, __ATOMIC_ACQUIRE),
                __atomic_load_n(&row.lastPluginStatus, __ATOMIC_RELAXED),
                __atomic_load_n(&row.lastOtherType, __ATOMIC_RELAXED)};
    }

    void note(unsigned owner, Stage stage, int32_t pid, uint32_t fence)
    {
        if (owner >= Count || pid <= 0 || !fence) return;
        Counter &counter = counters_[owner][stage];
        const uint64_t last = (uint64_t(uint32_t(pid)) << 32) | fence;
        __atomic_store_n(&counter.last, last, __ATOMIC_RELAXED);
        __atomic_add_fetch(&counter.count, 1u, __ATOMIC_RELEASE);
#ifndef NX769J_RESIDENT_IO
        if (owner == Backboardd && stage == Submitted && nx769j_smp_wake)
            nx769j_smp_wake();
#endif
    }

    Sample read(unsigned owner, Stage stage) const
    {
        const Counter &counter = counters_[owner][stage];
        const uint32_t count = __atomic_load_n(&counter.count, __ATOMIC_ACQUIRE);
        const uint64_t last = count ? __atomic_load_n(&counter.last, __ATOMIC_RELAXED) : 0;
        return {count, uint32_t(last >> 32), uint32_t(last)};
    }

private:
    static bool exactName(const char *a, const char *b)
    {
        while (*a && *a == *b) { ++a; ++b; }
        return !*a && !*b;
    }

    struct Counter { uint64_t last; uint32_t count; };
    Counter counters_[Count][StageCount]{};
    Discovery discovery_[Count]{};
};

extern GpuJobOwners gJobOwners;

} // namespace nx769j_gpu
