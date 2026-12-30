// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "L3Vote.h"
#include "ObserverPolicy.h"
#include "Bcl.h"

namespace nx769j_frame {
constexpr unsigned BaseKHz = 1400000, MidKHz = 1600000, TopKHz = 1800000;

// The observer owns this state. Neither PID 1 scanning nor a stale touch
// can raise the limit. Retain the original thermal controller independently.
struct Demand {
    unsigned ceiling[4]{}, consecutive[4]{}, l3KHz = 0;
    bool cool = false;
    void update(const nx769j_bcl::Guard &supply, const int *temp, bool healthy,
                const int *busy, bool active, bool finger) {
        int peak = 0;
        for (unsigned i = 0; i < nx769j_tsens::Groups; ++i) {
            healthy &= temp[i] > 0;
            if (temp[i] > peak) peak = temp[i];
        }
        const unsigned mv = supply.banks[1].mv;
        cool = healthy && supply.ready() && !supply.low && supply.band == nx769j_bcl::Normal &&
               mv > 3650 && mv <= 4650 && peak < (cool ? 580 : 550);
        l3KHz = 0;
        for (unsigned d = 1; d < 4; ++d) {
            unsigned cap = BaseKHz;
            if (cool && active && busy[d] >= 0 && busy[d] <= 100 &&
                (finger || busy[d] >= (ceiling[d] > BaseKHz ? 65 : 80))) {
                if (consecutive[d] < 3) ++consecutive[d];
                if (finger || consecutive[d] >= 2) cap = MidKHz;
                if (consecutive[d] >= 3 && busy[d] >= 90 && peak < 520 && mv > 3700)
                    cap = TopKHz;
            } else {
                consecutive[d] = 0;
            }
            ceiling[d] = cap;
            const unsigned l3 = cap == TopKHz ? 1555200 : cap == MidKHz ? 1200000 : 0;
            if (l3 > l3KHz) l3KHz = l3;
        }
    }
};

// Retain the boot request as a floor. Only the shared L3 row at +0x90
// may change. A second owner or a failed readback ends this session.
struct Level3 {
    nx769j_l3vote::Table table{};
    uint32_t raw[nx769j_l3vote::kRows]{}, enable = 0;
    unsigned initial = 0, last = 0, writes = 0;
    bool armed = false, failed = false;

    template<class Read, class Write>
    bool request(unsigned khz, Read read, Write write) {
        using namespace nx769j_l3vote;
        if (failed) return false;
        if (!armed && !khz) return true;
        auto stop = [&]() { failed = true; return false; };
        if (!armed) {
            enable = read(kRegEnable);
            if (!(enable & 1) || enable == UINT32_MAX) return stop();
            initial = last = read(kRegVote);
            for (unsigned i = 0; i < kRows; ++i) {
                raw[i] = read(kRegLut + i * 4);
                if (raw[i] == UINT32_MAX) return stop();
            }
            if (scan(raw, kRows, table) != Scan::Ok || initial >= table.rows) return stop();
            const unsigned first = table.khz[0] == kAltKhz ? 1 : 0;
            if (table.rows != 18 + first || table.khz[first] != 364800 ||
                table.khz[table.rows - 1] != 2035200) return stop();
            armed = true;
        }
        if (read(kRegVote) != last || read(kRegEnable) != enable) return stop();
        unsigned next = initial;
        for (unsigned i = initial + 1; i < table.rows; ++i)
            if (table.khz[i] <= khz && table.khz[i] <= 1555200) next = i;
        if (next == last) return true;
        if (read(kRegLut + last * 4) != raw[last] || read(kRegLut + next * 4) != raw[next] ||
            read(kRegEnable) != enable || read(kRegVote) != last) return stop();
        write(kRegVote, next);
        if (read(kRegVote) != next) return stop();
        last = next;
        ++writes;
        return true;
    }
};
} // namespace nx769j_frame
