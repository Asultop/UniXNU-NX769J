// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "WifiPcieLink.h"
#include "Nx769jWcnPower.h"
#include "WifiCrm.h"

namespace nx_wifi::platform {
struct Vectors {
    uint32_t device, firstEvent, count, translatorPa;
    int irqBase;
};
using Interrupt = void (*)(uint32_t device, uint32_t event);

// Register once on the worker before start. The independent AP owner holds
// the WCN baseline and DRV2 arbitration for the boot (see Nx769jWcnPower.h).
// claim reserves a cold RC0, GPIO16 and GPIO94..96, excludes BT transitions,
// pins both PCIe supply levels, the AOP/PDC setup, reference sources, Apps
// SMMU access and exclusive PCIe CRM client 0. A failed claim leaves no
// votes. The platform installs and restores bandwidth and D0 itself. Leave
// wcn.session empty. The platform claims before the first WCN command and
// releases after the last restored request. Both run under the WCN lock.
// No callback may enter the WCN API. owned callbacks must not sleep.
// owned must stay true until release, including during unwind. The provider
// must not revoke access while DMA is active. No callback reenters the worker.
// In interrupt mode route reserves 32 aligned events on the actual GIC ITS
// and registers the IRQ sink. drain masks and drains even a partial route.
// For polling, explicitly select polling and leave route and drain null.
// The worker still needs real PCIe, DMA and WCN ownership in either mode.
struct Providers {
    nx_radio::WcnGrant wcn;
    void *context;
    bool (*claim)(void *, unsigned master, unsigned slave);
    bool (*owned)(void *);
    bool (*release)(void *);
    bool (*route)(void *, uint32_t device, unsigned count, Interrupt, Vectors &);
    bool (*drain)(void *);
    bool polling = false;
    crm::Grant interconnect;
    // Leave interconnect empty and select coldCrm only when claim pins
    // AP read access to CRM, CLK and RC0 SM before GDSC enable, a trusted
    // command DB, the reference sources and exclusive HW0 (including IP0)
    // through release. This mode checks an inherited D3cold program and
    // both channels. It cannot initialize a dormant CRM or state manager.
    bool coldCrm = false;
};

bool install(const Providers &);
Result start(const transport::Resources &firmware, void (*wake)(), const nw_wifi_events &);
const char *status();
} // namespace nx_wifi::platform
