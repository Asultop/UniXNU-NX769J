// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace nx769j_frame {
// Method 21 uses at most 160 entries. One call-local index preserves
// original order, CPU tag conflicts, exact ranges and duplicate handles.
// Every caller still checks the full 64-bit handle after bucket selection.
struct ManifestIndex {
    static constexpr unsigned Max = 160, Buckets = 64;
    uint8_t head[Buckets], link[Max];
    uint32_t count;
    bool indexed;
    static unsigned bucket(uint64_t handle) {
        handle ^= handle >> 32;
        handle ^= handle >> 16;
        return unsigned(handle * 2654435769u) >> 26;
    }
    template<class Manifest>
    ManifestIndex(const Manifest &m, unsigned mappings) : count(m.count),
        indexed(count >= 5 && count <= Max && mappings >= 8) {
        if (!indexed) return;
        for (auto &h : head) h = uint8_t(count);
        for (unsigned i = count; i-- > 0;) {
            auto &h = head[bucket(m.entries[i].vm_handle)];
            link[i] = h;
            h = uint8_t(i);
        }
    }
    unsigned first(uint64_t handle) const { return indexed ? head[bucket(handle)] : 0; }
    unsigned next(unsigned i) const { return indexed ? link[i] : i + 1; }
};
} // namespace nx769j_frame
