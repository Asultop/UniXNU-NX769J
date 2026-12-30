// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host checks for the fail-closed NX769J Wi-Fi baseline producer.
#include "../Nx769jWifiProvider.h"
#include <cassert>
#include <cstdio>
#include <cstring>

using nx_wifi::provider::Baseline;
using nx_wifi::provider::Source;

static void addresses(uint32_t *out) {
    for (unsigned i = 0; i < 8; ++i) {
        out[2 * i] = 0x40000 + 0x100 * i;
        out[2 * i + 1] = out[2 * i] + 4;
    }
}

static void values(uint32_t *out) {
    static const uint32_t sample[] = {1800, 1, 1200, 1, 1800, 0, 1316, 1,
                                      916, 0, 1864, 0, 976, 0, 940, 0};
    std::memcpy(out, sample, sizeof(sample));
}

static void report(NX_RAIL_REPORT &box, const uint32_t *addresses, const uint32_t *values) {
    std::memset(&box, 0, sizeof(box));
    box.Tag = NX_RAIL_TAG;
    box.Epoch = 1;
    box.Result = NxRailCaptured;
    box.Count = NX_RAIL_WORDS;
    for (unsigned i = 0; i < NX_RAIL_WORDS; ++i) {
        box.Samples[i].Address = (i < 16 ? addresses[2 * (i / 2)] :
            0x40800 + 0x100 * (i / 2 - 8)) + (i & 1) * 4;
        box.Samples[i].State = NxRailObserved;
        box.Samples[i].Active = i < 16 ? values[i] : 100 + i;
        box.Samples[i].ActivePresent = 1;
    }
}

int main() {
    uint32_t addr[16], val[16], other[16];
    addresses(addr);
    values(val);
    const char *why = nullptr;
    Baseline baseline{};
    assert(nx_wifi::provider::fromValues(addr, val, Source::ReadOnly, baseline, &why));
    assert(baseline.source == Source::ReadOnly && baseline.prior[0].millivolts == 1800);
    assert(baseline.prior[3].millivolts == 1316 && baseline.prior[3].enabled);

    NX_RAIL_REPORT box{};
    report(box, addr, val);
    assert(NxRailValid(&box));
    assert(nx_wifi::provider::fromReport(&box, addr, baseline, &why));
    assert(baseline.source == Source::Report);

    assert(!nx_wifi::provider::fromReport(nullptr, addr, baseline, &why));
    box.Samples[0].ActivePresent = 0;
    assert(!nx_wifi::provider::fromReport(&box, addr, baseline, &why));
    box.Samples[0].ActivePresent = 1;
    box.Samples[1].InFlight = 1;
    assert(!nx_wifi::provider::fromReport(&box, addr, baseline, &why));
    box.Samples[1].InFlight = 0;
    assert(nx_wifi::provider::fromReport(&box, addr, baseline, &why));

    std::memcpy(other, val, sizeof(other));
    other[2] = 0;
    assert(!nx_wifi::provider::fromValues(addr, other, Source::ReadOnly, baseline, &why));
    std::memcpy(other, val, sizeof(other));
    other[2] = 1700;
    assert(!nx_wifi::provider::fromValues(addr, other, Source::ReadOnly, baseline, &why));
    std::memcpy(other, val, sizeof(other));
    other[6] = 0;
    assert(!nx_wifi::provider::fromValues(addr, other, Source::ReadOnly, baseline, &why));
    std::memcpy(other, val, sizeof(other));
    other[5] = 2;
    assert(!nx_wifi::provider::fromValues(addr, other, Source::ReadOnly, baseline, &why));

    NX_RAIL_REPORT denied{};
    denied.Tag = NX_RAIL_TAG;
    denied.Epoch = 9;
    denied.Result = NX_RAIL_PROVIDER_DENIED;
    denied.Status = NX_RAIL_EFI_ACCESS_DENIED;
    assert(nx_wifi::provider::denied(&denied));
    denied.Count = 1;
    assert(nx_wifi::provider::denied(&denied));
    denied.Count = NX_RAIL_PROVIDER_COUNT;
    assert(nx_wifi::provider::denied(&denied));
    denied.Count = NX_RAIL_PROVIDER_COUNT + 1;
    assert(!nx_wifi::provider::denied(&denied));
    denied.Count = 0;
    denied.Samples[0].InFlight = 1;
    assert(!nx_wifi::provider::denied(&denied));

    std::puts("PASS: Wi-Fi provider rejects missing, unstable and shared rail states");
    return 0;
}
