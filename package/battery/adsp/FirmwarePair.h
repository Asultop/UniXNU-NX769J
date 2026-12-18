// SPDX-License-Identifier: BSD-2-Clause-Patent
// The UFS publication thread owns all buffers until this call returns.
#pragma once
#include "Nx769jAdspPlan.h"

namespace nx769j_power {
struct FirmwarePair {
    struct Metadata {
        const uint8_t *bytes;
        uint64_t physical;
        size_t extent;
    } dtb, dsp;
    const uint8_t *image;
    size_t length;
    unsigned family;

    // D94AP uses a contiguous managed RAM window. Both wired metadata
    // extents must be inside it and the DSP destinations must be outside.
    bool valid(uint64_t base, uint64_t size) const {
        if (!image || length != NX_ADSP_SIZE + NX_ADSP_DTB_SIZE || (family != 1 && family != 2) ||
            !size || size > UINT64_MAX - base || base < NX_ADSP_BASE + NX_ADSP_SIZE ||
            nx_adsp_le32(image) != 0x4c474643) return false;
        const auto inside = [=](Metadata m, size_t used) {
            return m.bytes && m.extent >= used && !(m.extent & 4095) && !(m.physical & 4095) &&
                   m.physical >= base && m.extent <= size && m.physical - base <= size - m.extent;
        };
        return inside(dtb, NxAdspDtbHeaderBytes + NxAdspDtbHashBytes) &&
               inside(dsp, NxAdspHeaderBytes + NxAdspHashBytes) &&
               (dtb.physical + dtb.extent <= dsp.physical || dsp.physical + dsp.extent <= dtb.physical);
    }
};

// The two threads exchange only an authority bit. UFS keeps the actual
// metadata and image. No pointer can escape on a timeout or a late survey.
class BootGrant {
public:
    enum State : unsigned { Idle, Waiting, Granted, Closed };
    State state() const { return State(__atomic_load_n(&value, __ATOMIC_ACQUIRE)); }
    bool offer() { return change(Idle, Waiting); }
    bool grant() { return change(Waiting, Granted); }
    bool cancel() { return change(Waiting, Closed); }
    bool take() { return change(Granted, Closed); }
private:
    unsigned value = Idle;
    bool change(unsigned expected, unsigned next) {
        return __atomic_compare_exchange_n(&value, &expected, next, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    }
};
} // namespace nx769j_power

// Return a bitmask of PAS metadata which cannot yet be freed (DTB 1, DSP 2).
extern "C" unsigned nx769j_adsp_pair_verified(const nx769j_power::FirmwarePair *pair);
// Only a completed current-boot PIL transfer can request the production audit.
extern "C" bool nx769j_adsp_pil_pending(void);
