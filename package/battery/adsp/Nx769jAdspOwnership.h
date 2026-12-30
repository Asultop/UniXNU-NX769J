// SPDX-License-Identifier: BSD-2-Clause-Patent
// One cold ADSP ownership generation. The hardware proof is supplied by the
// platform and must remain live through every launch step.
#pragma once
#include <stdint.h>

namespace nx769j_power {
class AdspOwnership {
public:
    struct Proof {
        void *context = nullptr;
        bool (*live)(void *, uint64_t) = nullptr;
        bool (*initialHlos)(void *, uint64_t) = nullptr;
        bool (*quiesced)(void *, uint64_t) = nullptr;
    };

    bool arm(uint64_t generation, const Proof &proof) {
        if (armed_ || !generation || !proof.live || !proof.initialHlos || !proof.quiesced) return false;
        if (!proof.live(proof.context, generation) ||
            !proof.initialHlos(proof.context, generation) ||
            !proof.live(proof.context, generation) ||
            !proof.quiesced(proof.context, generation) ||
            !proof.live(proof.context, generation)) return false;
        generation_ = generation;
        proof_ = proof;
        armed_ = true;
        return true;
    }

    bool live() const {
        return armed_ && generation_ && proof_.live && proof_.live(proof_.context, generation_);
    }

    bool cold() const {
        return live() && proof_.initialHlos && proof_.initialHlos(proof_.context, generation_) &&
               live() && proof_.quiesced && proof_.quiesced(proof_.context, generation_) && live();
    }

    uint64_t generation() const { return armed_ ? generation_ : 0; }
    bool armed() const { return armed_; }

private:
    uint64_t generation_ = 0;
    Proof proof_{};
    bool armed_ = false;
};
} // namespace nx769j_power
