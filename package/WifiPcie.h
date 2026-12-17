// SPDX-License-Identifier: BSD-2-Clause-Patent
// PCIe0 GCC handoff only. Never access the downstream PCIe or QMP windows.
#pragma once
#include <stdint.h>
#include "Nx769jWifiBoard.h"

namespace nx_wifi {
enum class Status : unsigned { Stable, Map, Invalid, Changed };
struct Report {
    unsigned reads, off;
    uint32_t core, phy;
};

template<unsigned N, class Read, class Output>
Status sample(const unsigned (&offsets)[N], Read read, Output &out, uint32_t (&first)[N]) {
    out = {};
    bool nonzero = false;
    for (unsigned pass = 0; pass < 2; ++pass) {
        for (unsigned i = 0; i < N; ++i) {
            uint32_t value = read(offsets[i]);
            ++out.reads;
            if (value == UINT32_MAX) return Status::Invalid;
            if (pass && value != first[i]) return Status::Changed;
            first[i] = value;
            nonzero |= value != 0;
        }
    }
    return nonzero ? Status::Stable : Status::Invalid;
}

template<class Read>
Status inspect(Read read, Report &out) {
    uint32_t first[Count] = {};
    const auto status = sample(Offsets, read, out, first);
    if (status != Status::Stable) return status;
    out.core = first[0];
    out.phy = first[1];
    // Raw CLK_OFF indications, not permission to access the controller.
    for (unsigned i = 2; i < Count; ++i) out.off |= (first[i] >> 31) << (i - 2);
    return Status::Stable;
}
} // namespace nx_wifi
