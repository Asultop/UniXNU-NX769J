// SPDX-License-Identifier: BSD-2-Clause-Patent
// D94AP libIOReport simple channels for board-owned cumulative counters.
#pragma once
#include <stdint.h>
#include <stddef.h>

namespace nx_report {
constexpr uint64_t channels[] = {
    0x4e58504d53414d50ULL, // NXPMSAMP
    0x4e58504d4d495353ULL, // NXPMMISS
    0x4e58504d55534243ULL, // NXPMUSBC
};
constexpr unsigned count = sizeof(channels) / sizeof(channels[0]);
constexpr uint64_t mapping = 1;

struct Interest {
    uint64_t provider, channel;
    uint8_t format, reserved;
    uint16_t categories, elements;
    int16_t index;
};
struct Record {
    Interest interest;
    uint64_t timestamp, value, reserved[3];
};
static_assert(sizeof(Interest) == 24 && sizeof(Record) == 64, "arm64e report layout");

struct Selection {
    unsigned size;
    Interest items[count];
    uint64_t previous[count], owner;
    bool baseline;

    // Never dispatch a user-provided registry ID. Only the local public
    // legend is supported. Each channel can appear at most once per list.
    bool configure(const void *input, size_t bytes, uint64_t provider) {
        if (!input || !provider || size || bytes < 8) return false;
        unsigned n = 0;
        __builtin_memcpy(&n, input, sizeof(n));
        if (!n || n > count || bytes != 8 + n * sizeof(Interest)) return false;
        Selection next{};
        unsigned used = 0;
        for (unsigned i = 0; i < n; ++i) {
            auto &v = next.items[i];
            __builtin_memcpy(&v, static_cast<const uint8_t *>(input) + 8 + i * sizeof(v), sizeof(v));
            if (v.provider != provider || v.format != 1 || v.reserved || v.categories != 0x100 ||
                v.elements != 1 || v.index != 0) return false;
            unsigned channel = 0;
            while (channel < count && channels[channel] != v.channel) ++channel;
            if (channel == count || (used & (1u << channel))) return false;
            used |= 1u << channel;
        }
        next.size = n;
        *this = next;
        return true;
    }

    template<class Read>
    bool update(void *dst, size_t length, uint64_t stamp, bool delta, uint64_t key, Read read) {
        if (!size || size > count || !dst || length < size * sizeof(Record) ||
            (delta && baseline && owner != key)) return false;
        Record rows[count]{};
        uint64_t now[count]{};
        for (unsigned i = 0; i < size; ++i) {
            if (!read(items[i].channel, now[i])) return false;
            rows[i].interest = items[i];
            rows[i].timestamp = stamp;
            rows[i].value = now[i];
            if (delta && baseline) {
                if (now[i] < previous[i]) return false;
                rows[i].value -= previous[i];
            }
        }
        if (delta) {
            for (unsigned i = 0; i < size; ++i) previous[i] = now[i];
            baseline = true;
            owner = key;
        }
        __builtin_memcpy(dst, rows, size * sizeof(Record));
        __atomic_thread_fence(__ATOMIC_RELEASE);
        return true;
    }
};
}
