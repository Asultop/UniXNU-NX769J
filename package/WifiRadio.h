// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J Kiwi handoff. Inventory only. No clock, GPIO or RPMh requests.
#pragma once
#include <stddef.h>
#include "WifiPcie.h"
#include "QcomRpmh.h"

namespace nx_radio {
struct Clocks {
    unsigned reads, off;
    uint32_t se;
};

template<class Read>
nx_wifi::Status inspectClocks(Read read, Clocks &out) {
    constexpr unsigned count = sizeof(Branches) / sizeof(Branches[0]);
    uint32_t first[count] = {};
    const auto status = nx_wifi::sample(Branches, read, out, first);
    if (status != nx_wifi::Status::Stable) return status;
    out.se = first[0];
    for (unsigned i = 0; i < count; ++i) out.off |= (first[i] >> 31) << i;
    return status;
}

struct Pins {
    unsigned reads, mux, oe, input, latch;
};

template<class Read>
nx_wifi::Status inspectPins(Read read, Pins &out) {
    // Bit order: WLAN_EN, BT_EN, SW_CTRL, WLAN_SW_CTRL, PERST#, CLKREQ#, WAKE#.
    constexpr unsigned pins[] = {16, 17, 18, 19, 94, 95, 96};
    constexpr unsigned count = sizeof(pins) / sizeof(pins[0]);
    uint32_t first[count][2] = {};
    out = {};
    for (unsigned pass = 0; pass < 2; ++pass) {
        for (unsigned i = 0; i < count; ++i) {
            for (unsigned reg = 0; reg < 2; ++reg) {
                const uint32_t v = read(pins[i], reg * 4);
                ++out.reads;
                if (v == UINT32_MAX) return nx_wifi::Status::Invalid;
                if (pass && first[i][reg] != v) return nx_wifi::Status::Changed;
                first[i][reg] = v;
            }
        }
    }
    // All-low signals are possible. Raw latch bits remain useful with OE off.
    for (unsigned i = 0; i < count; ++i) {
        out.mux |= ((first[i][0] >> 2) & 15) << (4 * i);
        out.oe |= ((first[i][0] >> 9) & 1) << i;
        out.input |= (first[i][1] & 1) << i;
        out.latch |= ((first[i][1] >> 1) & 1) << i;
    }
    return nx_wifi::Status::Stable;
}

// Order matches nx769j_wifi.RAILS. Only the first six serve both radios.
// A resolved key is not evidence of a live supply or permission to vote.
// The lookup is the verified QcomRpmh command-database parser.
inline unsigned identify(const uint8_t *db, size_t bytes) {
    static_assert(sizeof(supplies) / sizeof(supplies[0]) == 8);
    uint32_t addresses[8] = {};
    unsigned valid = 0;
    for (unsigned i = 0; i < 8; ++i) {
        QcomRpmhResource rail{};
        if (qcom_cmd_db_find(db, bytes, supplies[i].key, &rail) != QcomRpmhOk ||
            !rail.address || (rail.address & 3)) continue;
        addresses[i] = rail.address;
        valid |= 1u << i;
        for (unsigned j = 0; j < i; ++j)
            if (addresses[j] == rail.address) valid &= ~((1u << i) | (1u << j));
    }
    return valid;
}
} // namespace nx_radio
