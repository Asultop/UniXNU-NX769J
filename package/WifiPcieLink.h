// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "WifiRuntime.h"

namespace nx_wifi::pcie {
// One cold PCIe0 instance. reserve runs after the WCN vote, on the sole
// worker. It must own the cold RC, provide valid pinned firmware, BAR,
// uncached SID 0x1401 SMMU arena and ITS routes, assert PERST#, enable
// WLAN_EN, establish ICC/GCC/TCSR votes, select XO and pulse both resets.
// Retain exclusive ownership (including PIPE mux and GPIO94) until withdraw.
// withdraw must reset and quiesce the port, drain IRQs and undo the lease
// even after partial reserve or training failure. Return false on uncertainty.
// IO callbacks take physical addresses and byte widths, preserve access size
// and order device accesses. Do not map or touch an unclocked block.
struct Lease {
    void *context;
    bool (*reserve)(void *, transport::Resources &);
    bool (*owned)(void *);
    bool (*withdraw)(void *);
    bool (*read)(void *, uint32_t pa, unsigned width, uint32_t &);
    bool (*write)(void *, uint32_t pa, unsigned width, uint32_t);
    void (*delayUs)(void *, unsigned);
};
enum class Stage {
    Idle, Reserve, Clocks, Reset, Controller, Phy, Pipe, Training, Route,
    Config, Endpoint, Bar, Ready, Released, Quarantined
};
Stage stage();
// install performs no hardware access. Use acquire/release as the runtime
// link callbacks. release must follow every acquire, including failures.
bool install(const Lease &);
bool acquire(transport::Resources &);
bool release();

#ifdef KERNEL
Result start(const Lease &, void (*wake)(), const nw_wifi_events &);
#endif
} // namespace nx_wifi::pcie
