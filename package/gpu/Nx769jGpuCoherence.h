// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace nx769j_coherence {
constexpr unsigned Words = 1024, Lines = 64;
// Four independent 4 KiB copies. The two NC controls must prove that
// dirty source and clean resident destination lines survived submission.
struct Evidence {
    unsigned dirtyLines, readNew, residentLines, writeNew, writeAfter, controlNew;
    bool passed() const {
        return dirtyLines >= 48 && dirtyLines <= Lines &&
               residentLines >= 48 && residentLines <= Lines &&
               readNew == Words && writeNew == Words &&
               writeAfter == Words && controlNew == Words;
    }
};

static inline uint32_t marker(unsigned page, unsigned word) {
    return 0x75000000u | (page << 16) | word;
}

// The CP proof qualifies read-only command buffers. It does not demonstrate
// render-target CCU coherency, CPU aliases of imports, or write-combined RAM.
template<class Memory>
bool eligible(const Memory *memory, unsigned permissions, unsigned passed) {
    return passed == 1 && permissions == 1 && memory && memory->system() &&
           !memory->imported() && !memory->writeCombined() && !memory->ownerUncached();
}

template<class Mapping>
bool skip(const Mapping &m, unsigned passed) {
    return m.writeback == 1 && m.shareability == 3 &&
           eligible(m.memory, m.permissions, passed);
}

// R76 experiment. Only large compositor-owned allocations may request the
// same WB inner-shareable mapping as the bidirectional CP control pages.
// Keep the initial publish, unmap, imports and non-render paths unchanged.
template<class Memory>
bool renderCandidate(const Memory *memory, unsigned permissions, unsigned passed) {
    return passed == 1 && permissions == 3 && memory && memory->system() &&
           !memory->imported() && !memory->writeCombined() && !memory->ownerUncached() &&
           !memory->leasedPa() && memory->bytes() >= (1u << 20);
}

template<class Mapping>
bool renderResident(const Mapping &m, unsigned passed) {
    return m.writeback == 1 && m.shareability == 3 &&
           renderCandidate(m.memory, m.permissions, passed);
}
}
