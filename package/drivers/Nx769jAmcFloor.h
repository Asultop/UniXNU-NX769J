// SPDX-License-Identifier: BSD-2-Clause-Patent
// Local active-command observations only. No writer history, PMIC
// measurement, sleep vote or authority to change any request is implied.
#pragma once
#include "Nx769jVoteSurvey.h"

namespace nx_touch_readback {
template<class Port> class Control;
struct AmcFloor {
    using A = nx769j_power::AdspBandwidth;
    using B = nx769j_power::AdspBcm;
    enum class Match : unsigned { Unavailable, Malformed, Below, Preserved };

    // Linux a79543c10b20, bcm-voter.c:qcom_icc_bcm_get_bw and tcs.h.
    // Keep the raw vote units. R312 showed the commit bit absent on LP0.
    struct Fields {
        uint16_t x = 0, y = 0;
    };
    struct Summary {
        Fields bcm[A::Count]{};
        uint32_t active = 0;
        uint32_t wcnZeroPairs = 0;
    };

private:
    template<class Port> friend class Control;
    static bool extract(unsigned id, uint32_t read, Fields &out) {
        if ((read & B::Commit) || !B::validWord(id,read)) return false;
        out = {uint16_t((read >> 14) & 0x3fff),uint16_t(read & 0x3fff)};
        return true;
    }

    // The caller checks both IRQ observations and the calibrated DRV2
    // window. A zero WCN pair contributes neither a voltage nor an enable.
    static bool decode(const Survey &survey, Summary &out) {
        out = {};
        Summary decoded{};
        for (unsigned i=0; i<Survey::count; ++i)
            if (survey.first[i]!=survey.second[i] || survey.first[i]==UINT32_MAX) return false;
        for (unsigned id=0; id<A::Count; ++id) {
            const unsigned i = Survey::arcs+id;
            if (survey.address[i]!=A::entries[id].address ||
                !extract(id,survey.first[i],decoded.bcm[id])) return false;
            if (survey.first[i] & B::Valid) decoded.active |= 1u<<id;
        }
        for (unsigned rail=0; rail<Survey::radio; ++rail) {
            const unsigned i = Survey::arcs+Survey::bcm+2*rail;
            if ((survey.address[i] & 0xffff000fu)!=0x40000 ||
                survey.address[i+1]!=survey.address[i]+4) return false;
            if (!survey.first[i] && !survey.first[i+1]) decoded.wcnZeroPairs |= 1u<<rail;
        }
        out = decoded;
        return true;
    }

    // Compare later READ responses in the same resource order. The
    // independent average and peak fields cannot compensate each other.
    // SH1 and ACV are masks. Preserve ACV bit 3 even if bit 0 is raised.
    static Match compare(const Summary &prior, const uint32_t (&read)[A::Count]) {
        bool below = false;
        for (unsigned id=0; id<A::Count; ++id) {
            Fields next{};
            if (!extract(id,read[id],next)) return Match::Malformed;
            const auto &base = prior.bcm[id];
            if (id==A::ACV || id==A::SH1) below |= (next.y & base.y)!=base.y;
            else below |= next.x<base.x || next.y<base.y;
        }
        return below ? Match::Below : Match::Preserved;
    }
};
} // namespace nx_touch_readback
