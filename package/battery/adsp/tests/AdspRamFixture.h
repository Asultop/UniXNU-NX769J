// SPDX-License-Identifier: BSD-2-Clause-Patent
// Use the physical sink's transfer loop on ordinary private host RAM.
#pragma once
#include <cassert>
#include <vector>
#include "../Nx769jAdspPhysical.h"

namespace nx769j_power {
struct AdspTestRam {
    static_assert(NX_ADSP_DTB_BASE + NX_ADSP_DTB_SIZE == NX_ADSP_BASE);
    static constexpr uint32_t Bytes = NX_ADSP_DTB_SIZE + NX_ADSP_SIZE;
    std::vector<uint32_t> words = std::vector<uint32_t>(Bytes / 4, 0xbbbbbbbb);
    bool normal = true, failWrite = false, failVerify = false, corruptTail = false;
    unsigned writes = 0, reads = 0, tails = 0;
    uint8_t *at(uint32_t address) {
        assert(address >= NX_ADSP_DTB_BASE && address - NX_ADSP_DTB_BASE < Bytes);
        return reinterpret_cast<uint8_t *>(words.data()) + (address - NX_ADSP_DTB_BASE);
    }
    template<class Live, class Visit>
    bool map(uint32_t address, uint32_t count, bool writing, Live &, Visit visit) {
        assert(!(address & 3) && address >= NX_ADSP_DTB_BASE && count &&
               uint64_t(address - NX_ADSP_DTB_BASE) + count <= Bytes);
        if (writing) {
            ++writes;
            if (count & 3) ++tails;
            if (failWrite) return false;
        } else {
            ++reads;
            if (failVerify) return false;
            if (corruptTail) at(address)[count - 1] ^= 1;
        }
        return visit(words.data() + (address - NX_ADSP_DTB_BASE) / 4, normal);
    }
};
using AdspTestSink = AdspMappedSink<AdspTestRam>;
} // namespace nx769j_power
