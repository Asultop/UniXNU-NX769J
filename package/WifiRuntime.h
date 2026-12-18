// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "WifiTransport.h"

namespace nx_wifi {
// One worker owns WLAN for the boot. The link owner must train PCIe0 after
// the WCN vote, pin the BAR, the SID 0x1401 uncached DMA arena and the
// disjoint MSI page, install all 32 routes or select the private polling
// sink, and supply verified firmware.
// On any failure (also partial acquire), release must quiesce the endpoint
// and drain IRQs before reclaiming resources. False pins the WCN vote.
// Open the native control endpoint before cfg80211 startup. Close must drain
// callbacks, including on a failed open. All callbacks run on the worker.
struct Owner {
    bool (*acquire)(transport::Resources &);
    bool (*release)();
    bool (*openControl)();
    void (*closeControl)();
};
enum class Result {
    Ok, Busy, Invalid, Power, Link, Memory, Control, Master, Driver, Fault, Timeout, Quarantined
};

// One-shot after the first successful power vote. start returning Ok means
// nw_wifi_start accepted the device. Firmware ready is a later checkpoint.
Result start(const Owner &, const nw_wifi_events &, const lx_platform &services);
#ifdef KERNEL
struct Link {
    bool (*acquire)(transport::Resources &);
    bool (*release)();
    // Signal the executor without waiting or taking socket or driver locks.
    void (*wake)();
};
Result start(const Link &, const nw_wifi_events &);
#endif
Result step(unsigned &waitMs);
// True when nw_mainline registered the interface. Association is separate.
bool stationReady();
Result stop();
// Called by the ITS owner with the allocated EventID. Wake the worker on true.
bool interrupt(uint32_t device, uint32_t event);
} // namespace nx_wifi
