// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "FrameManifest.h"

namespace nx769j_frame {
// Method 21 only probes mappings that survive the per-method filters.
// Keep the original threshold but build nothing for a fully filtered walk.
struct FrameLookup {
    uint8_t head[ManifestIndex::Buckets], link[ManifestIndex::Max];
    const unsigned count;
    const bool indexed;
    bool ready = false;

    template<class Manifest>
    FrameLookup(const Manifest &m, unsigned mappings)
        : count(m.count), indexed(count >= 5 && count <= ManifestIndex::Max && mappings >= 8) {}

    template<class Manifest>
    unsigned first(uint64_t handle, const Manifest &m) {
        if (!indexed) return 0;
        if (!ready) {
            for (auto &h : head) h = uint8_t(count);
            for (unsigned i = count; i-- > 0;) {
                auto &h = head[ManifestIndex::bucket(m.entries[i].vm_handle)];
                link[i] = h;
                h = uint8_t(i);
            }
            ready = true;
        }
        return head[ManifestIndex::bucket(handle)];
    }
    unsigned next(unsigned i) const { return indexed ? link[i] : i + 1; }
};
static_assert(sizeof(FrameLookup) <= 232);
}
