// SPDX-License-Identifier: BSD-2-Clause-Patent
// Bounded placement for NX769J ADSP PAS 36/1 images.
#pragma once
#include "AdspBoot.h"

namespace nx769j_power {
// The signed DSP program headers include byte lengths. Only the start
// address needs word alignment. Never round a load into the following gap.
inline bool adspExtent(unsigned id, uint32_t address, uint32_t count) {
    if (!count || (address & 3)) return false;
    if (id == AdspBoot::Dtb)
        return !(count & 3) && address >= NX_ADSP_DTB_BASE &&
               uint64_t(address - NX_ADSP_DTB_BASE) + count <= NX_ADSP_DTB_SIZE;
    return id == AdspBoot::Dsp && address >= NX_ADSP_BASE &&
           uint64_t(address - NX_ADSP_BASE) + count <= NX_ADSP_SIZE;
}

template<class Sink>
class AdspMemory {
public:
    explicit AdspMemory(Sink &sink) : sink(sink) {}

    template<class Live>
    bool place(unsigned id, uint32_t address, const uint8_t *source, uint32_t count, Live live) {
        if (!source || !adspExtent(id, address, count)) return false;
        // A readback maps the range again. Do not reopen memory after a
        // revoked write, even when the sink reported a successful store.
        return live() && sink.write(address, source, count, live) &&
               live() && sink.verify(address, source, count, live) && live();
    }

private:
    Sink &sink;
};
} // namespace nx769j_power
