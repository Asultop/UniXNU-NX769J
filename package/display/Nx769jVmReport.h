// SPDX-License-Identifier: BSD-2-Clause-Patent
// Bounded formatting for the NX769J VM page snapshot.
#pragma once

#include <stddef.h>
#include <stdint.h>

extern "C" int snprintf(char *text, size_t size, const char *format, ...);

namespace Nx769jVmReport {

struct Snapshot {
    uint32_t totalPages;
    uint32_t freePages;
    uint32_t activePages;
    uint32_t inactivePages;
    uint32_t wiredPages;
    uint32_t speculativePages;
    uint64_t purgeablePages;
    uint32_t availablePages;
    uint64_t maxBytes;
    uint64_t pageSize;
    uint64_t sampleUs;
};

static inline uint64_t bytes(uint32_t pages, uint64_t pageSize) {
    return uint64_t(pages) * pageSize;
}

static inline int format(char *out, int size, const Snapshot &snapshot) {
    if (!out || size <= 0 || !snapshot.pageSize) return -1;
    const int written = snprintf(out, unsigned(size),
        "NX769J VM max_bytes=%llu page_size=%llu pages total=%u free=%u active=%u inactive=%u wired=%u spec=%u purgeable=%llu available=%u available_bytes=%llu sample_us=%llu",
        (unsigned long long)snapshot.maxBytes, (unsigned long long)snapshot.pageSize,
        snapshot.totalPages, snapshot.freePages, snapshot.activePages, snapshot.inactivePages,
        snapshot.wiredPages, snapshot.speculativePages, (unsigned long long)snapshot.purgeablePages,
        snapshot.availablePages, (unsigned long long)bytes(snapshot.availablePages, snapshot.pageSize),
        (unsigned long long)snapshot.sampleUs);
    return written >= size ? -1 : written;
}

}  // namespace Nx769jVmReport
