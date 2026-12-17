// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "Nx769jDataWindow.h"
#include "PersistOverlay.h"

namespace nx_data {
// The caller serializes every Data operation with the sparse disk gate.
// The immutable loader seed remains the volume identity, never the replay.
struct Overlay {
    persist::Overlay disk;
    uint8_t *scratch;
    bool fresh;
    uint64_t writes;
    static constexpr unsigned Scratch = Run * Page, Bitmap = 8 * Page;

    template<class Store, class Load>
    bool open(Store &store, Load &load, const uint8_t *hash, uint64_t size, uint8_t *buffer) {
        if (!buffer || !hash || size != uint64_t(Pages) * Page || memcmp(hash, Seed, 32) ||
            disk.active || persist::windowBlocks(Pages) != Blocks || !store.check()) return false;
        scratch = buffer;
        if (!store.read(0, 1, scratch)) return false;
        fresh = persist::checkHeader(scratch, Pages, Seed, nullptr) != 0;
        if (fresh) {
            // A bad, foreign or partly initialized window must never be reset.
            // Read every byte before arming even a single header write.
            for (uint32_t i = 0; i < Blocks; i += Run) {
                unsigned n = Blocks - i < Run ? Blocks - i : Run;
                if (!store.read(i, n, scratch)) return false;
                for (unsigned j = 0; j < n * Page; ++j) if (scratch[j]) return false;
            }
            if (!store.check() || !store.read(0, 1, scratch)) return false;
            for (unsigned i = 0; i < Page; ++i) if (scratch[i]) return false;
            // The entire bitmap is already durable zero. Only install v1.
            persist::encodeHeader(scratch, Pages, Seed, 1);
            if (!store.initialize(scratch)) return false;
        }
        if (disk.open(store, Pages, Seed, false, scratch + Scratch) != persist::Open::Resumed ||
            disk.generation != 1 || (fresh && disk.present) || !store.check()) return false;
        return disk.forEachPresent(store, load, scratch, Run);
    }

    template<class Store, class Sparse>
    bool commit(Store &store, const Sparse &sparse, uint64_t at, uint64_t length) {
        if (!disk.active || !length || at >= uint64_t(Pages) * Page || length > uint64_t(Pages) * Page - at) return false;
        const uint64_t end = (at + length + Page - 1) / Page;
        for (uint64_t i = at / Page; i < end;) {
            const unsigned n = end - i < Run ? unsigned(end - i) : Run;
            for (unsigned j = 0; j < n; ++j) {
                const auto *page = sparse.find(i + j);
                if (!page) { disk.active = false; return false; }
                memcpy(scratch + j * Page, page, Page);
            }
            // Both the data and any changed presence sectors are FUA.
            if (!disk.writeRun(store, i, n, scratch)) { disk.active = false; return false; }
            i += n;
        }
        ++writes;
        return true;
    }
};
} // namespace nx_data
