// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "Nx769jGpuVote.h"

namespace nx769j_frame {
using Vote = nx769j_gpu::ResidentVote;

// GMU owns these SH0 (LLCC), MC0 (DDR) and ACV words. Never borrow
// an AP RSC slot. The new pair keeps the GPU clock at the render OPP.
struct Bandwidth {
    bool raised = false;
    uint64_t previous = 0, total = 0, jobs = 0, lastBusy = 0;
    unsigned samples = 0;

    template<class Table>
    static bool supported(const Table &t) {
        constexpr uint32_t xy = 10687500 / 1050;
        constexpr uint32_t word = 0x60000000u | (xy << 14) | xy;
        return t.bandwidth_count == 7 && t.ddr_count == 3 && t.ddr_wait_mask == 7 &&
               t.ddr_addresses[0] == 0x50004 && t.ddr_addresses[1] == 0x50000 &&
               t.ddr_addresses[2] == 0x50068 && t.ddr_data[4][0] == word &&
               t.ddr_data[4][1] == word && t.ddr_data[4][2] == 0x60000004u;
    }

    bool demand(unsigned target, unsigned mv, int peak, uint64_t now,
                uint64_t stamp, uint64_t completed, uint64_t ticks) {
        if (target != Vote::Render || peak <= 0 || peak >= 550 || mv <= 3650 ||
            mv > 4650 || !stamp || stamp > now || now - stamp >= 32000000 ||
            !completed || !ticks) {
            previous = total = jobs = lastBusy = samples = 0;
            return false;
        }
        if (stamp != previous || completed != jobs || ticks != total) {
            if (!previous || stamp <= previous || stamp - previous >= 32000000 ||
                completed <= jobs || ticks <= total) {
                samples = 0;
                lastBusy = 0;
            } else {
                // At least 4 ms of GPU work in each of two successive
                // fresh retirement samples. Never extend on a repeated poll.
                const uint64_t delta = ticks - total;
                if (delta >= 76800 && delta <= 614400) {
                    if (samples < 2) ++samples;
                    if (samples == 2) lastBusy = stamp;
                } else samples = 0;
            }
            previous = stamp;
            jobs = completed;
            total = ticks;
        }
        return lastBusy && now >= lastBusy && now - lastBusy < 64000000;
    }

    template<class Send>
    bool transition(Vote &policy, unsigned target, bool high, Send send) {
        high = high && target == Vote::Render;
        const bool ok = policy.transition(target, [&](unsigned level) {
            return send(level, high && level == Vote::Render);
        }, high != raised);
        raised = ok && high;
        return ok;
    }
};
} // namespace nx769j_frame
