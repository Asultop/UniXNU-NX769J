// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stddef.h>
#include "Nx769jWifiBoard.h"
#include "WcnPower.h"
#include "../firmware/charger/owner/NxRailReport.h"

namespace nx_radio {
// A VRM command block starts at offset 0. Offsets 4 and 8 are enable
// and mode, even when no other selected supply aliases that block.
constexpr bool wcnVoltageAddress(uint32_t address) {
    return (address & 0xffff000fu) == 0x40000u;
}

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
    // An uncertain in-flight request blocks even idempotent get/put calls.
    int (*health)(void *) = nullptr;
    // Called under the same lock after the last WLAN vote is restored.
    int (*endWlan)(void *) = nullptr;
};

// Pass a read-only copy of the NX769J command database. The copy is only
// needed during binding. Without a provider both get calls return ENXIO.
int bindWcnPower(const WcnProvider &, const uint8_t *db, size_t bytes);

// Independent, verified HLOS requests indexed by supplies[]. Initial DT
// voltages and the RAM51-54 all-zero DRV2 responses are not valid baselines.
struct WcnVote {
    uint32_t address, millivolts, enabled;
};
// Both admission and DRV2 binding use the same CNSS limits. A rail that
// is already enabled will be left untouched. USB/audio own L15B and UFS
// owns L3C and S1C, so none of these three may be raised from idle here.
inline bool wcnVoltageValid(unsigned i, uint32_t mv) {
    static constexpr unsigned low[] = {1800, 1200, 1776, 1224, 904, 1856, 500, 300};
    static constexpr unsigned high[] = {1800, 1200, 1860, 1348, 1064, 2000, 1036, 1004};
    return i < 8 && mv >= low[i] && mv <= high[i];
}
inline bool wcnStateValid(unsigned i, uint32_t mv, uint32_t enabled) {
    return i < 8 && enabled <= 1 && (enabled ? mv == supplies[i].microvolts / 1000U :
                                     i != 0 && i != 1 && i != 3);
}
// Optional exclusive PCIe session. claim can sleep under the WCN lock.
// release must handle partial claims, including a claim that returned false.
// owned and quiesced cannot sleep. No callback may call the WCN API.
struct WlanSession {
    void *context;
    bool (*claim)(void *);
    bool (*owned)(void *);
    bool (*quiesced)(void *);
    bool (*release)(void *);
};
struct WcnGrant {
    WcnVote prior[8];
    void *context;
    // The owner pins the baseline, all other AP users of these supplies,
    // reference clocks and DRV2 IRQ handling through the last put. Exclude
    // uncoordinated DRV2 writers (including USB and camera). Check the same
    // grant on every access. Neither callback may sleep or reenter.
    bool (*owned)(void *);
    bool (*ready)(void *, unsigned radio);
    // Leave false until the NX769J Kiwi sequence is independently qualified.
    bool wlanQualified;
    WlanSession session{};
};

// Expose an uncertain first take or failed rollback to the worker even
// when the WLAN owner bit was never published.
bool wlanPowerReleased();

// Boot-lifetime DRV2 mapping at 0x17a20000. Ordered callbacks use byte
// offsets. Binding only inspects the cmd-db copy. No probe starts the radio.
struct WcnRsc {
    void *context;
    uint32_t (*read)(void *, unsigned);
    void (*write)(void *, unsigned, uint32_t);
    void (*delayUs)(void *, unsigned);
};
// Independent Bluetooth-only handoff. The AP owner supplies its own eight
// prior votes, pins the current boot epoch and excludes WLAN transitions,
// other rail writers and DRV2 IRQ handlers. The report is only a cross-check.
// owned attests the supplied original votes for the entire lease. ready
// covers UART14, its clock and IRQ, GPIO17 and GPIO24..27. quiesced confirms
// BT shutdown before any rail withdrawal. Callbacks cannot sleep or reenter.
struct BluetoothOwner {
    uint64_t epoch;
    WcnVote prior[8];
    void *context;
    bool (*owned)(void *, uint64_t epoch, const WcnVote *prior, unsigned count);
    bool (*ready)(void *, uint64_t epoch);
    bool (*quiesced)(void *, uint64_t epoch);
};
// Bind once before starting the Bluetooth worker. Keep report and callback
// contexts pinned for this boot. Binding issues no hardware transactions.
int bindBluetoothOwner(const BluetoothOwner &, const volatile NX_RAIL_REPORT *,
                       const WcnRsc &, const uint32_t *db, size_t bytes);
int bindWcnDrv2(const WcnGrant &, const WcnRsc &, const uint32_t *db, size_t bytes);
#ifdef KERNEL
int bindWcnDrv2(const WcnGrant &, volatile uint32_t *drv2, size_t mappedBytes,
                const uint32_t *db, size_t bytes);
#endif
} // namespace nx_radio
