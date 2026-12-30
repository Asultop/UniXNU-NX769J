// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J WCN7850. Match the AP owner's prior requests to this boot's
// observations before allowing the wireless worker to start.
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOLib.h>
#include "Nx769jWifiProvider.h"
#include "WifiPlatformPort.h"
#include "battery/adsp/CmdDb.h"
#include "battery/adsp/AdspRails.h"
#include "battery/adsp/Drv2.h"

namespace nx_wifi::provider {
namespace {
using nx769j_power::AdspRails;
using nx769j_power::AdspVotes;
using nx769j_power::Drv2;

struct Owner {
    platform::Providers grant;
    uint64_t epoch;
    const volatile NX_RAIL_REPORT *report;
    uint32_t addresses[16];
    Baseline baseline;
    bool claimed;
};

Owner owner;
const char *reason;
enum Phase : unsigned { Empty, Publishing, Offered, Checking, Installed, Rejected };
unsigned phase;

bool live() {
    const auto &w = owner.grant.wcn;
    return owner.report && owner.report->Epoch == owner.epoch &&
           w.owned(w.context) && owner.report->Epoch == owner.epoch;
}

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
    bool acquire(AdspVotes &) const { return regs && live() && nx769j_power::appsDrv2.acquire(Drv2::Wcn); }
    bool owned() const { return regs && live() && nx769j_power::appsDrv2.owned(Drv2::Wcn); }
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

bool commandDb(uint32_t *addresses) {
    if (!addresses) return false;
    Window window{};
    if (!window.open(nx_radio::CmdDbBase, nx_radio::CmdDbSize, false)) return false;
    uint32_t *first = static_cast<uint32_t *>(IOMallocData(nx_radio::CmdDbSize));
    uint32_t *second = static_cast<uint32_t *>(IOMallocData(nx_radio::CmdDbSize));
    bool stable = first && second;
    if (stable) {
        for (unsigned i = 0; i < nx_radio::CmdDbSize / 4; ++i) first[i] = window.words[i];
        __asm__ volatile("dmb oshld" ::: "memory");
        for (unsigned i = 0; i < nx_radio::CmdDbSize / 4; ++i) second[i] = window.words[i];
        __asm__ volatile("dmb oshld" ::: "memory");
        stable = !__builtin_memcmp(first, second, nx_radio::CmdDbSize);
    }
    window.close();
    if (stable) {
        for (unsigned i = 0; i < 8; ++i) {
            nx769j_power::CmdDb db{first, 0};
            nx769j_power::Resource resource{};
            if (!db.find(nx_radio::supplies[i].key, 4, resource) ||
                !nx_radio::wcnVoltageAddress(resource.address) ||
                resource.address != owner.grant.wcn.prior[i].address) {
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
    if (!live()) return false;
    if (owner.baseline.source == Source::ReadOnly) return denied(owner.report);
    if (owner.baseline.source != Source::Report) return false;
    Baseline observed{};
    const char *why = nullptr;
    if (!fromReport(owner.report, owner.addresses, observed, &why) ||
        observed.source != owner.baseline.source) return false;
    return owner.report->Epoch == owner.epoch &&
           !__builtin_memcmp(owner.baseline.prior, observed.prior, sizeof(owner.baseline.prior));
}

bool drvFree() {
    return __atomic_load_n(&nx769j_power::appsDrv2.owner, __ATOMIC_ACQUIRE) == Drv2::Free;
}

bool claim(void *, unsigned master, unsigned slave) {
    if (owner.claimed || master != platform::iccMaster || slave != platform::iccSlave ||
        !baselineValid() || !drvFree()) return false;
    owner.claimed = owner.grant.claim(owner.grant.context, master, slave);
    return owner.claimed;
}

// DRV2 arbitration is per command. A free slot grants no PCIe ownership,
// and a transient touch request between commands does not revoke the AP lease.
bool grantOwned(void *) { return baselineValid(); }
bool platformOwned(void *) {
    return owner.claimed && baselineValid() && owner.grant.owned(owner.grant.context);
}

bool release(void *) {
    if (!owner.claimed) return true;
    if (!platformOwned(nullptr) || nx769j_power::appsDrv2.owned(Drv2::Wcn) ||
        !owner.grant.release(owner.grant.context)) return false;
    owner.claimed = false;
    return true;
}

bool ready(void *, unsigned radio) {
    const auto &w = owner.grant.wcn;
    return radio == SHENG_WCN_WLAN && baselineValid() && drvFree() && w.ready(w.context, radio);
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
bool installChecked(const volatile NX_RAIL_REPORT *report) {
    owner.report = report;
    const auto &w = owner.grant.wcn;
    reason = "wcn-owner-stale";
    if (!live() || !w.ready(w.context, SHENG_WCN_WLAN)) return false;
    reason = "wcn-report-unusable";
    if (!NxRailValid(report) && !denied(report)) return false;
    reason = "wcn-drv2-busy";
    if (!drvFree()) return false;
    uint32_t addresses[16] = {};
    reason = "wcn-command-db";
    if (!commandDb(addresses)) return false;
    Baseline baseline{};
    if (NxRailValid(report)) {
        if (!fromReport(report, addresses, baseline, &reason)) return false;
    } else if (denied(report) && live()) {
        if (!readBaseline(addresses, baseline)) return false;
    } else {
        reason = "wcn-report-unusable";
        return false;
    }

    reason = "wcn-owner-mismatch";
    if (__builtin_memcmp(w.prior, baseline.prior, sizeof(w.prior))) return false;
    __builtin_memcpy(owner.addresses, addresses, sizeof(addresses));
    owner.baseline = baseline;
    if (!ready(nullptr, SHENG_WCN_WLAN)) return false;
    platform::Providers providers{};
    providers.wcn = w;
    providers.wcn.context = &owner;
    providers.wcn.owned = grantOwned;
    providers.wcn.ready = ready;
    providers.context = &owner;
    providers.claim = claim;
    providers.owned = platformOwned;
    providers.release = release;
    providers.route = nullptr;
    providers.drain = nullptr;
    providers.polling = true;
    providers.coldCrm = true;
    if (!platform::install(providers)) {
        reason = "wcn-platform-install";
        return false;
    }
    reason = baseline.source == Source::Report ? "provider-report" : "provider-read-only";
    printf("NX769J WIFI provider baseline=%s install=1 polling=1 cold-crm=1 rails=8\n",
           baseline.source == Source::Report ? "report" : "read-only");
    return true;
}
} // namespace

bool bindOwner(uint64_t epoch, const platform::Providers &p) {
    const auto &w = p.wcn;
    if (!epoch || !w.owned || !w.ready || !w.wlanQualified || w.session.claim ||
        w.session.owned || w.session.quiesced || w.session.release ||
        !p.claim || !p.owned || !p.release || !p.polling || p.route || p.drain ||
        !p.coldCrm || !crm::cold::vacant(p.interconnect)) return false;
    for (unsigned i = 0; i < 8; ++i) {
        const auto &v = w.prior[i];
        if (!nx_radio::wcnVoltageAddress(v.address) ||
            !nx_radio::wcnVoltageValid(i, v.millivolts) ||
            !nx_radio::wcnStateValid(i, v.millivolts, v.enabled)) return false;
        for (unsigned j = 0; j < i; ++j)
            if (v.address == w.prior[j].address) return false;
    }
    unsigned expected = Empty;
    if (!__atomic_compare_exchange_n(&phase, &expected, Publishing, false,
                                     __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return false;
    owner.grant = p;
    owner.epoch = epoch;
    __atomic_store_n(&phase, Offered, __ATOMIC_RELEASE);
    return true;
}

bool install(const volatile NX_RAIL_REPORT *report, const char **why) {
    unsigned expected = Offered;
    if (!__atomic_compare_exchange_n(&phase, &expected, Checking, false,
                                     __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        if (why) *why = expected == Empty ? "wcn-owner-missing" : "wcn-owner-unavailable";
        return false;
    }
    const bool ok = installChecked(report);
    if (why) *why = reason;
    __atomic_store_n(&phase, ok ? Installed : Rejected, __ATOMIC_RELEASE);
    return ok;
}

const char *status() {
    const unsigned state = __atomic_load_n(&phase, __ATOMIC_ACQUIRE);
    return state == Installed || state == Rejected ? reason : "idle";
}
} // namespace nx_wifi::provider
