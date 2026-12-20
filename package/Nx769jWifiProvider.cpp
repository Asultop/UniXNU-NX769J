// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J WCN7850 ownership slice. The verified UEFI report is preferred. The
// denied-provider marker permits two identical DRV2 read commands. No rail is
// written here, and every missing or unstable value leaves the worker unstarted.
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOLib.h>
#include "Nx769jWifiProvider.h"
#include "WifiPlatformPort.h"
#include "QcomRpmh.h"
#include "battery/adsp/AdspRails.h"
#include "battery/adsp/Drv2.h"

namespace nx_wifi::provider {
namespace {
using nx769j_power::AdspRails;
using nx769j_power::AdspVotes;
using nx769j_power::Drv2;

struct Window {
    IOMemoryMap *map;
    volatile uint32_t *words;
    bool open(uint32_t base, uint32_t bytes, bool write) {
        if (map) return false;
        IODeviceMemory *memory = IODeviceMemory::withRange(base, bytes);
        if (!memory) return false;
        map = memory->map(kIOMapAnywhere | kIOMapInhibitCache |
                          (write ? 0 : kIOMapReadOnly));
        memory->release();
        if (!map || !map->getVirtualAddress() || map->getLength() < bytes ||
            (map->getVirtualAddress() & 3)) {
            close();
            return false;
        }
        words = reinterpret_cast<volatile uint32_t *>(map->getVirtualAddress());
        return true;
    }
    void close() {
        if (map) map->release();
        map = nullptr;
        words = nullptr;
    }
};

struct ReadBus {
    volatile uint32_t *regs;
    bool acquire(AdspVotes &) const { return regs && nx769j_power::appsDrv2.acquire(Drv2::Wcn); }
    bool owned() const { return regs && nx769j_power::appsDrv2.owned(Drv2::Wcn); }
    void release() const { nx769j_power::appsDrv2.release(Drv2::Wcn); }
    uint32_t read(unsigned offset) {
        if (!owned() || offset >= nx769j_power::AppsRsc::Size) return ~0u;
        const uint32_t value = regs[offset / 4];
        __asm__ volatile("dmb oshld" ::: "memory");
        return value;
    }
    void write(unsigned offset, uint32_t value) {
        if (!owned() || offset >= nx769j_power::AppsRsc::Size) return;
        regs[offset / 4] = value;
        __asm__ volatile("dsb sy" ::: "memory");
    }
    void delay(unsigned us) const { IODelay(us); }
    bool canRaise() const { return false; }
    unsigned touchAddress() const { return 0; }
};

struct Owner {
    const volatile NX_RAIL_REPORT *report;
    uint32_t addresses[16];
    Baseline baseline;
    bool claimed;
};

Owner owner;
const char *reason;
bool installed;

bool commandDb(uint32_t *addresses) {
    if (!addresses) return false;
    Window window{};
    if (!window.open(nx_radio::CmdDbBase, nx_radio::CmdDbSize, false)) return false;
    uint32_t *first = static_cast<uint32_t *>(IOMallocData(nx_radio::CmdDbSize));
    uint32_t *second = static_cast<uint32_t *>(IOMallocData(nx_radio::CmdDbSize));
    bool stable = first && second;
    if (stable) {
        for (unsigned i = 0; i < nx_radio::CmdDbSize / 4; ++i) first[i] = window.words[i];
        for (unsigned i = 0; i < nx_radio::CmdDbSize / 4; ++i) second[i] = window.words[i];
        __asm__ volatile("dmb oshld" ::: "memory");
        stable = !__builtin_memcmp(first, second, nx_radio::CmdDbSize);
    }
    window.close();
    if (stable) {
        for (unsigned i = 0; i < 8; ++i) {
            QcomRpmhResource resource{};
            if (qcom_cmd_db_find(reinterpret_cast<const uint8_t *>(first), nx_radio::CmdDbSize,
                                 nx_radio::supplies[i].key, &resource) != QcomRpmhOk ||
                !resource.address) {
                stable = false;
                break;
            }
            for (unsigned j = 0; j < i; ++j)
                if (addresses[2 * j] == resource.address ||
                    addresses[2 * j + 1] == resource.address ||
                    addresses[2 * j] == resource.address + 4 ||
                    addresses[2 * j + 1] == resource.address + 4) stable = false;
            if (!stable) break;
            addresses[2 * i] = resource.address;
            addresses[2 * i + 1] = resource.address + 4;
        }
    }
    if (first) IOFreeData(first, nx_radio::CmdDbSize);
    if (second) IOFreeData(second, nx_radio::CmdDbSize);
    return stable;
}

bool baselineValid() {
    if (owner.baseline.source == Source::None) return false;
    if (owner.baseline.source != Source::Report) return true;
    Baseline observed{};
    const char *why = nullptr;
    if (!fromReport(owner.report, owner.addresses, observed, &why) ||
        observed.source != owner.baseline.source) return false;
    return !__builtin_memcmp(owner.baseline.prior, observed.prior, sizeof(owner.baseline.prior));
}

bool claim(void *, unsigned master, unsigned slave) {
    if (owner.claimed || master != platform::iccMaster || slave != platform::iccSlave ||
        !baselineValid()) return false;
    const unsigned current = __atomic_load_n(&nx769j_power::appsDrv2.owner, __ATOMIC_ACQUIRE);
    if (current != Drv2::Free && current != Drv2::Wcn) return false;
    owner.claimed = true;
    return true;
}

bool drvAvailable() {
    const unsigned current = __atomic_load_n(&nx769j_power::appsDrv2.owner, __ATOMIC_ACQUIRE);
    return current == Drv2::Free || current == Drv2::Wcn;
}

bool grantOwned(void *) { return baselineValid() && drvAvailable(); }
bool platformOwned(void *) { return owner.claimed && baselineValid(); }

bool release(void *) {
    if (!owner.claimed) return true;
    const unsigned current = __atomic_load_n(&nx769j_power::appsDrv2.owner, __ATOMIC_ACQUIRE);
    if (current != Drv2::Free && current != Drv2::Wcn) return false;
    owner.claimed = false;
    return true;
}

bool ready(void *, unsigned radio) {
    if (radio != SHENG_WCN_WLAN || !baselineValid()) return false;
    const unsigned current = __atomic_load_n(&nx769j_power::appsDrv2.owner, __ATOMIC_ACQUIRE);
    return current == Drv2::Free || current == Drv2::Wcn;
}

bool readBaseline(const uint32_t *addresses, Baseline &baseline) {
    Window window{};
    if (!window.open(nx769j_power::AppsRsc::Base, nx769j_power::AppsRsc::Size, true)) {
        reason = "wcn-baseline-map";
        return false;
    }
    ReadBus bus{window.words};
    AdspRails<ReadBus> rails(bus);
    uint32_t first[16], second[16];
    for (unsigned i = 0; i < 16; ++i) first[i] = second[i] = ~0u;
    const auto rc = rails.readOnlyValues(addresses, first, 16, second);
    window.close();
    if (rc != nx769j_power::AdspRailResult::Ok) {
        printf("NX769J WIFI baseline read=%u held=%u\n", unsigned(rc), unsigned(rails.held()));
        reason = "wcn-baseline-read";
        return false;
    }
    for (unsigned i = 0; i < 8; ++i) {
        const unsigned a = 2 * i;
        printf("NX769J WIFI rail=%s addr=0x%x mv=%u/%u en=%u/%u target=%u\n",
               nx_radio::supplies[i].key, addresses[a], first[a], second[a], first[a+1],
               second[a+1], nx_radio::supplies[i].microvolts / 1000);
    }
    if (__builtin_memcmp(first, second, sizeof(first))) {
        reason = "wcn-baseline-unstable";
        return false;
    }
    return fromValues(addresses, first, Source::ReadOnly, baseline, &reason);
}
} // namespace

bool install(const volatile NX_RAIL_REPORT *report, const char **why) {
    if (installed) {
        if (why) *why = "wcn-provider-installed";
        return true;
    }
    reason = "wcn-baseline-source";
    if (!report) {
        if (why) *why = reason;
        return false;
    }
    uint32_t addresses[16] = {};
    if (!commandDb(addresses)) {
        reason = "wcn-command-db";
        if (why) *why = reason;
        return false;
    }
    Baseline baseline{};
    if (NxRailValid(report)) {
        if (!fromReport(report, addresses, baseline, &reason)) {
            if (why) *why = reason;
            return false;
        }
    } else if (denied(report)) {
        if (!readBaseline(addresses, baseline)) {
            if (why) *why = reason;
            return false;
        }
    } else {
        reason = "wcn-report-unusable";
        if (why) *why = reason;
        return false;
    }

    const unsigned drvOwner = __atomic_load_n(&nx769j_power::appsDrv2.owner, __ATOMIC_ACQUIRE);
    if (drvOwner != Drv2::Free && drvOwner != Drv2::Wcn) {
        reason = "wcn-drv2-busy";
        if (why) *why = reason;
        return false;
    }
    owner = {};
    owner.report = report;
    __builtin_memcpy(owner.addresses, addresses, sizeof(addresses));
    owner.baseline = baseline;
    platform::Providers providers{};
    for (unsigned i = 0; i < 8; ++i) providers.wcn.prior[i] = baseline.prior[i];
    providers.wcn.context = &owner;
    providers.wcn.owned = grantOwned;
    providers.wcn.ready = ready;
    providers.wcn.wlanQualified = true;
    providers.context = &owner;
    providers.claim = claim;
    providers.owned = platformOwned;
    providers.release = release;
    providers.route = nullptr;
    providers.drain = nullptr;
    providers.polling = true;
    providers.coldCrm = true;
    if (!platform::install(providers)) {
        owner = {};
        reason = "wcn-platform-install";
        if (why) *why = reason;
        return false;
    }
    installed = true;
    reason = baseline.source == Source::Report ? "provider-report" : "provider-read-only";
    printf("NX769J WIFI provider baseline=%s install=1 polling=1 cold-crm=1 rails=8\n",
           baseline.source == Source::Report ? "report" : "read-only");
    if (why) *why = reason;
    return true;
}

const char *status() { return reason ? reason : "idle"; }
} // namespace nx_wifi::provider
