// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "FrameManifest.h"

namespace nx769j_frame {
// Method 21 only probes mappings that survive the per-method filters.
// Keep the original threshold but build nothing for a fully filtered walk.
struct FrameProbe {
    // All five loops stop at i >= count. 0xff is outside every legal
    // manifest and lets the compiler initialize the heads with a constant.
    static_assert(ManifestIndex::Max < 255);
    uint8_t head[128], link[ManifestIndex::Max];
    const unsigned count;
    const bool indexed;
    bool ready = false;
    static inline unsigned bucket(uint64_t h) {
        h ^= h >> 32;
        h ^= h >> 16;
        return uint32_t(h * 2654435769u) >> 25;
    }

    template<class Manifest>
    FrameProbe(const Manifest &m, unsigned mappings)
        : count(m.count), indexed(count >= 5 && count <= ManifestIndex::Max && mappings >= 8) {}

    template<class Manifest>
    unsigned first(uint64_t handle, const Manifest &m) {
        if (!indexed) return 0;
        if (__builtin_expect(!ready, 0)) {
            __builtin_memset(head, 0xff, sizeof(head));
            for (unsigned i = count; i-- > 0;) {
                auto &h = head[bucket(m.entries[i].vm_handle)];
                link[i] = h;
                h = uint8_t(i);
            }
            ready = true;
        }
        return head[bucket(handle)];
    }
    unsigned next(unsigned i) const { return indexed ? link[i] : i + 1; }
};
static_assert(sizeof(FrameProbe) <= 296);
}
