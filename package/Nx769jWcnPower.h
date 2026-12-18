// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stddef.h>
#include "Nx769jWifiBoard.h"
#include "WcnPower.h"

namespace nx_radio {
// One boot-lifetime regulator owner. Callbacks run under a sleepable lock,
// return positive errno and cannot reenter the WCN API. Preflight checks
// the external consumers, clock prerequisites and requested transition.
// Take/drop change only the WCN lease. Failure leaves that lease unchanged.
// In particular, dropping ldoc3 or smpc1 must preserve the UFS vote and
// dropping ldob15 must preserve the USB and audio votes.
struct WcnProvider {
    void *context;
    int (*preflight)(void *, unsigned radio, unsigned heldMask);
    int (*take)(void *, const RadioSupply &, uint32_t vrmAddress);
    int (*drop)(void *, const RadioSupply &, uint32_t vrmAddress);
    // Indices into supplies[], in validated CNSS order. Leave wlan false
    // until the board's WLAN sequence has been qualified.
    bool wlan;
    unsigned wlanOrder[8];
};

// Pass a read-only copy of the NX769J command database. The copy is only
// needed during binding. Without a provider both get calls return ENXIO.
int bindWcnPower(const WcnProvider &, const uint8_t *db, size_t bytes);
} // namespace nx_radio
