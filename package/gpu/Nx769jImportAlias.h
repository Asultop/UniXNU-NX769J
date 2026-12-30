// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

#include "NativeAdrenoMemory.h"

// Callers hold the driver lock. Two views can have different handles, base
// VAs, lengths or segment lists. Only share a cache operation after checking
// the entire pinned backing, the interval and the kind of operation.
class NativeAdrenoVm;
namespace nx769j_alias {
inline bool eligible(const NativeAdrenoMemory *m)
{
    return m && m->importedDescriptor() && m->deviceReferences() &&
           !m->ownerUncached() && !m->quarantined() && !m->leasedPa() &&
           !m->system() && !m->writeCombined() && !m->mapping() &&
           m->needsAcquireDeviceWrites() && m->spans() && m->spanCount();
}

inline bool same(const NativeAdrenoMemory *a, const NativeAdrenoMemory *b)
{
    if (a == b || !eligible(a) || !eligible(b) || a->bytes() != b->bytes() ||
        a->spanCount() != b->spanCount() || !a->bytes()) return false;
    const auto *x = a->spans(), *y = b->spans();
    size_t cursor = 0;
    for (size_t i = 0; i < a->spanCount(); ++i) {
        if (x[i].offset != cursor || y[i].offset != cursor ||
            x[i].physical != y[i].physical || x[i].bytes != y[i].bytes ||
            !x[i].bytes || !x[i].physical || ((x[i].physical | x[i].bytes) & 4095) ||
            x[i].physical > UINT64_MAX - x[i].bytes ||
            x[i].bytes > a->bytes() - cursor) return false;
        cursor += x[i].bytes;
    }
    return cursor == a->bytes();
}

// Bounded search per scoped pass. Overflow performs ordinary maintenance.
// Neither a lookup nor a CPU tag inserts a proof. Only a successful physical
// operation (or a pinned task scheduled earlier in the same batch) can do so.
class Pass {
    struct Entry {
        const NativeAdrenoMemory *memory;
        size_t offset, bytes;
        bool writes;
        unsigned index;
    };
    Entry entries[4];
    unsigned count = 0;
public:
    unsigned prior(const NativeAdrenoMemory *m, size_t offset, size_t bytes, bool writes) const
    {
#if defined(NX769J_GPU_ALIAS_PROOF) && NX769J_GPU_ALIAS_PROOF
        return priorChecked(m, offset, bytes, writes, same);
    }
private:
    friend class ::NativeAdrenoVm;
    template<class Compare>
    unsigned priorChecked(const NativeAdrenoMemory *m, size_t offset, size_t bytes,
                          bool writes, Compare same) const
    {
#endif
        if (!eligible(m) || !bytes || offset > m->bytes() || bytes > m->bytes() - offset ||
            ((offset | bytes) & 4095)) return 0;
        for (unsigned i = 0; i < count; ++i) {
            const Entry &e = entries[i];
            if (e.offset == offset && e.bytes == bytes && e.writes == writes &&
                same(e.memory, m)) return e.index;
        }
        return 0;
    }
public:
    void remember(const NativeAdrenoMemory *m, size_t offset, size_t bytes,
                  bool writes, unsigned index = 1)
    {
        if (count < 4 && eligible(m))
            entries[count++] = {m, offset, bytes, writes, index};
    }
};
}
