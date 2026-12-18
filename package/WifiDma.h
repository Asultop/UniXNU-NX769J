// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "WifiTransport.h"

namespace nx_wifi {
// Accessed only by the Ath12kWifi executor. Keep the allocation index in
// normal kernel memory outside the endpoint's uncached stage-1 mapping.
// Only the live spans are stored. Removing one joins both neighbouring holes.
struct DmaArena {
    struct Span { uint32_t offset, bytes; };
    Span *live;
    unsigned count, capacity;
    uint8_t *base;
    uint32_t iova, length;

    static void sync() {
#if defined(__aarch64__) || defined(__arm64__)
        __asm__ volatile("dsb osh" ::: "memory");
#else
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
    }

    void *allocate(size_t bytes, uint64_t *bus) {
        if (bus) *bus = 0;
        if (!bytes || bytes > length || count == capacity) return nullptr;
        // BHI and QMI regions need natural IOVA alignment even when the
        // owner's arena begins partway through the CNSS pool.
        uint32_t alignment = 64;
        if (bytes >= 4096) while (alignment < bytes) alignment *= 2;
        uint32_t cursor = iova;
        for (unsigned i = 0; i <= count; ++i) {
            const uint32_t at = (cursor + alignment - 1) & ~(alignment - 1);
            const uint32_t end = iova + (i == count ? length : live[i].offset);
            if (at <= end && bytes <= end - at) {
                for (unsigned j = count; j > i; --j) live[j] = live[j - 1];
                live[i] = {at - iova, uint32_t(bytes)};
                ++count;
                void *p = base + (at - iova);
                __builtin_memset(p, 0, bytes);
                sync();
                if (bus) *bus = at;
                return p;
            }
            if (i < count) cursor = end + live[i].bytes;
        }
        return nullptr;
    }

    unsigned find(uintptr_t offset, size_t bytes) const {
        if (!bytes || bytes > length || offset > length - bytes) return count;
        unsigned lo = 0, hi = count;
        while (lo < hi) {
            const unsigned mid = (lo + hi) / 2;
            if (live[mid].offset <= offset) lo = mid + 1;
            else hi = mid;
        }
        if (!lo || offset - live[lo - 1].offset + bytes > live[lo - 1].bytes) return count;
        return lo - 1;
    }

    uint64_t map(void *p, size_t bytes) const {
        const uintptr_t offset = uintptr_t(p) - uintptr_t(base);
        if (find(offset, bytes) == count) return 0;
        sync();
        return iova + offset;
    }

    bool release(size_t bytes, void *p, uint64_t bus) {
        const uintptr_t offset = uintptr_t(p) - uintptr_t(base);
        const unsigned i = find(offset, 1);
        // lx_dma_kfree and nw_qrtr_mhi release by pointer with both fields zero.
        if (i == count || live[i].offset != offset ||
            ((bytes || bus) && (bytes != live[i].bytes || bus != iova + offset))) return false;
        sync();
        --count;
        for (unsigned j = i; j < count; ++j) live[j] = live[j + 1];
        return true;
    }
};
} // namespace nx_wifi
