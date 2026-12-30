// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J WCN7850 ownership handoff. Baseline parsing is plain data so the
// host tests can reject missing, dirty and shared-rail states before any MMIO.
#pragma once
#include <stdint.h>
#include "../firmware/charger/owner/NxRailReport.h"
#include "Nx769jWcnPower.h"

namespace nx_wifi::platform { struct Providers; }

namespace nx_wifi::provider {
enum class Source : unsigned { None, Report, ReadOnly };

struct Baseline {
    Source source = Source::None;
    nx_radio::WcnVote prior[8] = {};
};

inline bool denied(const volatile NX_RAIL_REPORT *report) {
    if (!report || report->Tag != NX_RAIL_TAG || !report->Epoch ||
        report->Result != NX_RAIL_PROVIDER_DENIED ||
        report->Status != NX_RAIL_EFI_ACCESS_DENIED ||
        report->Count > NX_RAIL_PROVIDER_COUNT)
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
    if (!addresses || !values || (source != Source::Report && source != Source::ReadOnly)) {
        if (why) *why = "wcn-baseline-argument";
        return false;
    }
    Baseline result{};
    result.source = source;
    for (unsigned i = 0; i < 8; ++i) {
        const uint32_t address = addresses[2 * i];
        const uint32_t millivolts = values[2 * i], enabled = values[2 * i + 1];
        if (!nx_radio::wcnVoltageAddress(address) ||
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
        if (!nx_radio::wcnVoltageValid(i, millivolts)) {
            if (why) *why = "wcn-baseline-voltage";
            return false;
        }
        if (!nx_radio::wcnStateValid(i, millivolts, enabled)) {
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
    if (!addresses || !NxRailValid(report)) {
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
            high.Dirty || enable.Dirty ||
            (high.CachedPresent && high.Cached != high.Active) ||
            (enable.CachedPresent && enable.Cached != enable.Active)) {
            if (why) *why = "wcn-baseline-report-unstable";
            return false;
        }
        values[2 * i] = high.Active;
        values[2 * i + 1] = enable.Active;
    }
    return fromValues(addresses, values, Source::Report, out, why);
}

// The independent AP owner calls this once before nx769j_wifi_late. The
// epoch and prior requests must come from that same boot's active owner.
// Its callback contexts remain live through the last release. This board
// adapter only supports polling and a cold CRM reservation.
bool bindOwner(uint64_t epoch, const platform::Providers &);

// The worker checks the loader observation against that handoff. A report
// or a pair of DRV2 reads alone cannot authorize PCIe or WCN.
bool install(const volatile NX_RAIL_REPORT *, const char **why);
const char *status();
} // namespace nx_wifi::provider
