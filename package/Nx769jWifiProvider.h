// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J WCN7850 ownership handoff. Baseline parsing is plain data so the
// host tests can reject missing, dirty and shared-rail states before any MMIO.
#pragma once
#include <stdint.h>
#include "../firmware/charger/owner/NxRailReport.h"
#include "Nx769jWcnPower.h"

namespace nx_wifi::provider {
enum class Source : unsigned { None, Report, ReadOnly };

struct Baseline {
    Source source = Source::None;
    nx_radio::WcnVote prior[8] = {};
};

inline bool denied(const volatile NX_RAIL_REPORT *report) {
    if (!report || report->Tag != NX_RAIL_TAG || !report->Epoch ||
        report->Result != NX_RAIL_PROVIDER_DENIED ||
        report->Status != NX_RAIL_EFI_ACCESS_DENIED || report->Count)
        return false;
    for (unsigned i = 0; i < NX_RAIL_WORDS; ++i) {
        const volatile NX_RAIL_SAMPLE &s = report->Samples[i];
        if (s.Address || s.State || s.Cached || s.CachedPresent || s.Active ||
            s.ActivePresent || s.Dirty || s.InFlight)
            return false;
    }
    return true;
}

inline bool fromValues(const uint32_t *addresses, const uint32_t *values,
                       Source source, Baseline &out, const char **why) {
    static constexpr unsigned low[] = {1800, 1200, 1776, 1224, 904, 1856, 500, 300};
    static constexpr unsigned high[] = {1800, 1200, 1860, 1348, 1064, 2000, 1036, 1004};
    if (!addresses || !values || source == Source::None) {
        if (why) *why = "wcn-baseline-argument";
        return false;
    }
    Baseline result{};
    result.source = source;
    for (unsigned i = 0; i < 8; ++i) {
        const uint32_t address = addresses[2 * i];
        const uint32_t millivolts = values[2 * i], enabled = values[2 * i + 1];
        if ((address & 0xffff000fU) != 0x40000U ||
            addresses[2 * i + 1] != address + 4 || enabled > 1) {
            if (why) *why = "wcn-baseline-format";
            return false;
        }
        for (unsigned j = 0; j < i; ++j) {
            if (addresses[2 * j] == address || addresses[2 * j + 1] == address ||
                addresses[2 * j] == address + 4 || addresses[2 * j + 1] == address + 4) {
                if (why) *why = "wcn-baseline-duplicate";
                return false;
            }
        }
        if (millivolts < low[i] || millivolts > high[i]) {
            if (why) *why = "wcn-baseline-voltage";
            return false;
        }
        if ((i == 0 || i == 1 || i == 3) &&
            (!enabled || millivolts * 1000U != nx_radio::supplies[i].microvolts)) {
            if (why) *why = "wcn-baseline-shared";
            return false;
        }
        result.prior[i] = {address, millivolts, enabled};
    }
    out = result;
    return true;
}

inline bool fromReport(const volatile NX_RAIL_REPORT *report, const uint32_t *addresses,
                       Baseline &out, const char **why) {
    if (!NxRailValid(report)) {
        if (why) *why = "wcn-baseline-report-invalid";
        return false;
    }
    uint32_t values[16] = {};
    for (unsigned i = 0; i < 8; ++i) {
        const volatile NX_RAIL_SAMPLE &high = report->Samples[2 * i];
        const volatile NX_RAIL_SAMPLE &enable = report->Samples[2 * i + 1];
        if (high.Address != addresses[2 * i] || enable.Address != addresses[2 * i + 1] ||
            high.State != NxRailObserved || enable.State != NxRailObserved ||
            !high.ActivePresent || !enable.ActivePresent || high.InFlight || enable.InFlight ||
            high.Dirty || enable.Dirty) {
            if (why) *why = "wcn-baseline-report-unstable";
            return false;
        }
        values[2 * i] = high.Active;
        values[2 * i + 1] = enable.Active;
    }
    return fromValues(addresses, values, Source::Report, out, why);
}

// Kernel glue. It maps the command database, uses the verified report or a
// two-pass DRV2 read command fallback, validates the complete baseline and
// installs the polling/cold-CRM platform owner before the worker thread exists.
bool install(const volatile NX_RAIL_REPORT *, const char **why);
const char *status();
} // namespace nx_wifi::provider
