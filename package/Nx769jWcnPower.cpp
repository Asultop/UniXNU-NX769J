// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jWcnPower.h"
#include "Nx769jWifiProvider.h"
#include "QcomRpmh.h"
#include "battery/adsp/Drv2.h"
#include "battery/adsp/ProxyPower.h"
#ifdef KERNEL
#include <IOKit/IOLocks.h>
#include <IOKit/IOLib.h>
#include <sys/errno.h>
#else
#include <cerrno>
#include <mutex>
#endif

namespace {
using namespace nx_radio;
static_assert(sizeof(supplies) / sizeof(supplies[0]) == 8);
// NX769J Android bt-kernel/pwr/btpower.c, bt_vregs_info_kiwi.
// vdd-aon, vdd-rfaOp8 and vdd-dig resolve to one smpc3 output.
constexpr unsigned btOrder[] = {0, 1, 4, 3, 5, 2};
constexpr unsigned wlanBit = 1u << SHENG_WCN_WLAN;
constexpr unsigned btBit = 1u << SHENG_WCN_BLUETOOTH;

#ifdef KERNEL
IOLock *lock;
struct Guard {
    IOLock *value;
    Guard() : value(__atomic_load_n(&lock, __ATOMIC_ACQUIRE)) {
        if (!value) {
            IOLock *candidate = IOLockAlloc();
            if (!candidate) return;
            if (__atomic_compare_exchange_n(&lock, &value, candidate, false,
                                            __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
                value = candidate;
            else IOLockFree(candidate);
        }
        if (value) IOLockLock(value);
    }
    ~Guard() { if (value) IOLockUnlock(value); }
    explicit operator bool() const { return value != nullptr; }
};
#else
std::mutex lock;
struct Guard {
    std::lock_guard<std::mutex> guard{lock};
    explicit operator bool() const { return true; }
};
#endif

WcnProvider provider;
uint32_t addresses[8];
unsigned owners, releasing;
unsigned held, order[8], count;
bool pendingWlan;

int checked(int error) { return error < 0 ? EIO : error; }
int providerHealth() {
    return provider.health ? checked(provider.health(provider.context)) : 0;
}

// NX769J DRV2 v3.2, active TCS1. Like GoodixVote, restore disabled
// command words and keep the reservation on an uncertain transaction.
struct Controller {
    using Drv2 = nx769j_power::Drv2;
    static constexpr unsigned tcs = nx769j_power::AppsRsc::Tcs, stride = 0x2a0;
    static constexpr unsigned slot = 1, bit = 1u << slot, base = tcs + slot * stride;
    static constexpr unsigned wait = base + 0x20, ctl = base + 0x24, idle = base + 0x28;
    static constexpr unsigned enable = base + 0x2c, first = base + 0x34, next = first + 24;
    static constexpr unsigned mode = 1u << 16, trigger = 1u << 24;
    WcnGrant grant;
    WcnRsc bus;
    int fault;
    bool reserved;

    int health() {
        if (!fault && !grant.owned(grant.context)) fault = EIO;
        if (!fault && reserved && !grant.session.owned(grant.session.context)) fault = EIO;
        return fault;
    }
    int begin(unsigned radio, unsigned heldMask) {
        const auto &s = grant.session;
        if (s.claim && (heldMask || reserved)) return EBUSY;
        if (!grant.ready(grant.context, radio)) return EBUSY;
        if (!s.claim || radio != SHENG_WCN_WLAN) return 0;
        // Hold the BT exclusion across PCIe preflight, every DRV2 request
        // and final rollback. No new owner bit is visible during claim.
        if (!s.claim(s.context)) {
            if (!s.release(s.context)) return fault = EIO;
            return EBUSY;
        }
        reserved = true;
        return health();
    }
    int end() {
        if (!reserved) return 0;
        if (health() || !grant.session.release(grant.session.context)) return fault = EIO;
        reserved = false;
        return 0;
    }
    bool owned() {
        if (!nx769j_power::appsDrv2.owned(Drv2::Wcn)) fault = EIO;
        return !health();
    }
    uint32_t read(unsigned at) { return owned() ? bus.read(bus.context, at) : ~0u; }
    bool set(unsigned at, uint32_t value) {
        if (!owned()) return false;
        bus.write(bus.context, at, value);
        return read(at) == value && owned();
    }
    bool available(unsigned mask) {
        if (read(0) != 0x30200 || (read(tcs + 4) & 7)) return false;
        for (unsigned i = 0; i < 3; ++i) {
            unsigned at = tcs + i * stride;
            if (read(at + 0x28) != 1 || read(at + 0x2c) != (i == slot ? mask : 0) ||
                (read(at + 0x24) & trigger)) return false;
        }
        return !(read(tcs + 4) & 7);
    }
    bool irq(unsigned value) {
        uint32_t old = read(tcs);
        return old != ~0u && set(tcs, (old & ~bit) | (value & bit));
    }
    struct Pair { uint32_t address, value; };
    bool programmed(const Pair (&pair)[2]) {
        for (unsigned i = 0; i < 2; ++i) {
            unsigned at = i ? next : first;
            if (read(at) != 0x10108 || read(at + 4) != pair[i].address ||
                read(at + 8) != pair[i].value) return false;
        }
        const uint32_t mask = read(tcs);
        return mask != ~0u && (mask & bit) && read(wait) == 3 && read(enable) == 3;
    }
    int release(int result) {
        if (!owned() || !nx769j_power::appsDrv2.release(Drv2::Wcn)) return fault = EIO;
        return result;
    }
    int issue(const Pair (&pair)[2]) {
        if (health()) return fault;
        if (!nx769j_power::appsDrv2.acquire(Drv2::Wcn)) return EBUSY;
        if (!available(0)) return release(EBUSY);
        constexpr unsigned fields[] = {ctl, wait, first, first + 4, first + 8, next, next + 4, next + 8};
        uint32_t saved[8];
        const uint32_t before = read(tcs);
        if (before == ~0u) return release(EBUSY);
        for (unsigned i = 0; i < 8; ++i) {
            saved[i] = read(fields[i]);
            if (saved[i] == ~0u) return release(EBUSY);
        }
        if ((saved[0] & ~mode) || saved[1] > 0xffff || !available(0)) return release(EBUSY);
        for (unsigned i = 0; i < 8; ++i)
            if (read(fields[i]) != saved[i]) return release(EBUSY);

        // Never clear an inherited interrupt. Any failure from here on
        // quarantines DRV2, including a timeout after a partial VRM change.
        if (!set(ctl, 0)) return fault = EIO;
        for (unsigned i = 0; i < 2; ++i) {
            unsigned at = i ? next : first;
            if (!set(at, 0x10108) || !set(at + 4, pair[i].address) ||
                !set(at + 8, pair[i].value)) return fault = EIO;
        }
        if (!set(wait, 3) || !set(enable, 3) || !irq(bit) || !set(ctl, mode) ||
            !programmed(pair) || !available(3) || read(ctl) != mode || !owned()) return fault = EIO;
        bus.write(bus.context, ctl, mode | trigger);
        for (unsigned poll = 0; ; ++poll) {
            const uint32_t pending = read(tcs + 4);
            if (read(0) != 0x30200 || (pending & (7u & ~bit))) return fault = EIO;
            if ((pending & bit) && read(idle) == 1 && (read(first + 12) & ~1u) == 0x10100 &&
                (read(next + 12) & ~1u) == 0x10100) break;
            if (poll == 1999) return fault = ETIMEDOUT;
            bus.delayUs(bus.context, 10);
        }
        if (!programmed(pair) || (read(ctl) & ~trigger) != mode || !set(ctl, mode) ||
            !set(ctl, 0) || !set(enable, 0) || !set(wait, 0) || read(idle) != 1 ||
            (read(tcs + 4) & 7) != bit || !owned()) return fault = EIO;
        bus.write(bus.context, tcs + 8, bit);
        if (!available(0)) return fault = EIO;
        for (unsigned i = 8; i; --i)
            if (!set(fields[i - 1], saved[i - 1])) return fault = EIO;
        if (!irq(before) || !available(0)) return fault = EIO;
        return release(0);
    }
    int change(const RadioSupply &rail, uint32_t address, bool on) {
        if (health()) return fault;
        if (!on && reserved && !grant.session.quiesced(grant.session.context)) return EBUSY;
        const auto &prior = grant.prior[&rail - supplies];
        if (address != prior.address) return EINVAL;
        if (prior.enabled) return 0; // Includes every external consumer.
        // Voltage first on take. Disable before restoring the exact idle
        // request on release. No mode, sleep or wake writes.
        if (on) return issue({{address, rail.microvolts / 1000}, {address + 4, 1}});
        return issue({{address + 4, 0}, {address, prior.millivolts}});
    }
};
Controller controller;

// Protected by the same WCN lock as the regulator controller. The report
// parser is shared with WLAN, without installing a PCIe or CRM provider.
struct BluetoothBinding {
    BluetoothOwner owner;
    const volatile NX_RAIL_REPORT *report;
    uint32_t addresses[16];
    bool revoked;

    bool matches() const {
        nx_wifi::provider::Baseline observed{};
        return report && report->Epoch == owner.epoch &&
            nx_wifi::provider::fromReport(report, addresses, observed, nullptr) &&
            report->Epoch == owner.epoch &&
            !__builtin_memcmp(observed.prior, owner.prior, sizeof(owner.prior));
    }
    bool live() {
        if (revoked) return false;
        if (matches() && owner.owned(owner.context, owner.epoch, owner.prior, 8) && matches())
            return true;
        revoked = true;
        return false;
    }
    bool ready() {
        if (!live()) return false;
        const bool ok = owner.ready(owner.context, owner.epoch);
        return live() && ok;
    }
    bool quiet() {
        if (!live()) return false;
        const bool idle = owner.quiesced(owner.context, owner.epoch);
        return live() && idle;
    }
};
BluetoothBinding bluetooth;

// Undo only successful takes, in reverse acquisition order. A failed drop
// keeps its prerequisites and its position for the next cleanup attempt.
int trim(unsigned keepOwners) {
    const unsigned keep = keepOwners & wlanBit ? 0xffu : keepOwners & btBit ? 0x3fu : 0;
    for (unsigned end = count; end; --end) {
        const unsigned index = order[end - 1];
        if (keep & (1u << index)) continue;
        int error = checked(provider.drop(provider.context, supplies[index], addresses[index]));
        if (error) return error;
        held &= ~(1u << index);
        for (unsigned j = end; j < count; ++j) order[j - 1] = order[j];
        --count;
    }
    // A later trim can finish a rollback that stopped on a busy DRV2.
    if (!(keepOwners & wlanBit) && pendingWlan) {
        if (provider.endWlan) {
            if (int error = checked(provider.endWlan(provider.context))) return error;
        }
        pendingWlan = false;
    }
    return 0;
}
} // namespace

static int bindLocked(const WcnProvider &candidate, const uint8_t *db, size_t bytes) {
    if (!candidate.preflight || !candidate.take || !candidate.drop || !db || bytes != CmdDbSize)
        return EINVAL;
    if (candidate.wlan) {
        unsigned seen = 0;
        for (unsigned i : candidate.wlanOrder) {
            if (i >= 8 || (seen & (1u << i))) return EINVAL;
            seen |= 1u << i;
        }
    }
    if (provider.take) return EBUSY;
    for (unsigned i = 0; i < 8; ++i) {
        QcomRpmhResource rail{};
        if (qcom_cmd_db_find(db, bytes, supplies[i].key, &rail) != QcomRpmhOk ||
            !wcnVoltageAddress(rail.address)) return ENXIO;
        for (unsigned j = 0; j < i; ++j)
            if (addresses[j] == rail.address) return ENXIO;
        addresses[i] = rail.address;
    }
    provider = candidate;
    return 0;
}

int nx_radio::bindWcnPower(const WcnProvider &candidate, const uint8_t *db, size_t bytes) {
    Guard guard;
    return guard ? bindLocked(candidate, db, bytes) : ENOMEM;
}

static int bindDrv2Locked(const WcnGrant &grant, const WcnRsc &bus, const uint32_t *db,
                          size_t bytes, bool bluetoothOnly) {
    if (!grant.owned || !grant.ready || !bus.read || !bus.write || !bus.delayUs ||
        !db || bytes != CmdDbSize || (uintptr_t(db) & 3)) return EINVAL;
    const auto &s = grant.session;
    if ((s.claim || s.owned || s.quiesced || s.release) &&
        (!s.claim || !s.owned || !s.quiesced || !s.release || !grant.wlanQualified)) return EINVAL;
    if (provider.take) return EBUSY;
    // Provider limits and CNSS order from pineapple-kiwi-cnss.dtsi and the
    // two NX769J stock trees. Never import OPD2404/NX789J regulator names.
    for (unsigned i = 0; i < 8; ++i) {
        const WcnVote &v = grant.prior[i];
        nx769j_power::CmdDb copy{db, 0};
        nx769j_power::Resource rail{};
        if (!copy.find(supplies[i].key, 4, rail) || rail.address != v.address ||
            !wcnVoltageAddress(v.address)) return ENXIO;
        if (v.enabled > 1 || !wcnVoltageValid(i, v.millivolts)) return EINVAL;
        if (!wcnStateValid(i, v.millivolts, v.enabled)) return EBUSY;
    }
    WcnProvider ops{
        &controller,
        [](void *, unsigned radio, unsigned mask) {
            return controller.begin(radio, mask);
        },
        [](void *, const RadioSupply &rail, uint32_t addr) { return controller.change(rail, addr, true); },
        [](void *, const RadioSupply &rail, uint32_t addr) { return controller.change(rail, addr, false); },
        grant.wlanQualified, {0, 1, 7, 6, 4, 5, 3, 2},
        [](void *) { return controller.health(); },
        [](void *) { return controller.end(); }
    };
    if (bluetoothOnly) {
        ops.drop = [](void *, const RadioSupply &rail, uint32_t addr) {
            if (!bluetooth.quiet()) return bluetooth.revoked ? EIO : EBUSY;
            return controller.change(rail, addr, false);
        };
    }
    controller = {grant, bus, 0, false};
    return bindLocked(ops, reinterpret_cast<const uint8_t *>(db), bytes);
}

int nx_radio::bindWcnDrv2(const WcnGrant &grant, const WcnRsc &bus, const uint32_t *db, size_t bytes) {
    Guard guard;
    return guard ? bindDrv2Locked(grant, bus, db, bytes, false) : ENOMEM;
}

int nx_radio::bindBluetoothOwner(const BluetoothOwner &candidate, const volatile NX_RAIL_REPORT *report,
                                 const WcnRsc &bus, const uint32_t *db, size_t bytes) {
    if (!candidate.epoch || !candidate.owned || !candidate.ready || !candidate.quiesced || !report)
        return EINVAL;
    Guard guard;
    if (!guard) return ENOMEM;
    if (provider.take || !nx769j_power::appsDrv2.owned(nx769j_power::Drv2::Free)) return EBUSY;
    bluetooth = {candidate, report, {}, false};
    WcnGrant grant{};
    for (unsigned i = 0; i < 8; ++i) {
        grant.prior[i] = bluetooth.owner.prior[i];
        bluetooth.addresses[2*i] = grant.prior[i].address;
        bluetooth.addresses[2*i+1] = grant.prior[i].address + 4;
    }
    grant.owned = [](void *) { return bluetooth.live(); };
    grant.ready = [](void *, unsigned radio) {
        return radio == SHENG_WCN_BLUETOOTH && bluetooth.ready() && bluetooth.quiet();
    };
    // Keep WLAN disabled and its session empty. Reject missing, denied,
    // all-zero or conflicting reports before the controller is published.
    int error = ENXIO;
    if (bluetooth.ready() && bluetooth.quiet())
        error = bindDrv2Locked(grant, bus, db, bytes, true);
    if (error) bluetooth = {};
    return error;
}

#ifdef KERNEL
int nx_radio::bindWcnDrv2(const WcnGrant &grant, volatile uint32_t *drv2, size_t mappedBytes,
                          const uint32_t *db, size_t bytes) {
    if (!drv2 || (uintptr_t(drv2) & 3) || mappedBytes != nx769j_power::AppsRsc::Size) return EINVAL;
    const WcnRsc bus{
        const_cast<uint32_t *>(drv2),
        [](void *ptr, unsigned off) {
            uint32_t value = static_cast<volatile uint32_t *>(ptr)[off / 4];
            __asm__ volatile("dmb oshld" ::: "memory");
            return value;
        },
        [](void *ptr, unsigned off, uint32_t value) {
            static_cast<volatile uint32_t *>(ptr)[off / 4] = value;
            __asm__ volatile("dsb sy" ::: "memory");
        },
        [](void *, unsigned us) { IODelay(us); }
    };
    return bindWcnDrv2(grant, bus, db, bytes);
}
#endif

extern "C" int sheng_wcn_power_get(unsigned radio) {
    if (radio > SHENG_WCN_BLUETOOTH) return EINVAL;
    Guard guard;
    if (!guard) return ENOMEM;
    const unsigned bit = 1u << radio;
    if (!provider.take || (bit == wlanBit && !provider.wlan)) return ENXIO;
    if (int error = providerHealth()) return error;
    if (releasing & bit) return EBUSY;
    if (owners & bit) return 0;
    if (releasing) return EBUSY;
    // Finish any failed rollback before granting a new lease.
    if (int error = trim(owners)) return error;
    if (int error = checked(provider.preflight(provider.context, radio, held))) return error;
    // A failed take can leave rails behind before owners is published.
    // Track the rollback even when there is no PCIe release callback.
    if (bit == wlanBit) pendingWlan = true;
    const unsigned *sequence = bit == wlanBit ? provider.wlanOrder : btOrder;
    const unsigned length = bit == wlanBit ? 8 : 6;
    for (unsigned step = 0; step < length; ++step) {
        const unsigned index = sequence[step];
        if (held & (1u << index)) continue;
        int error = checked(provider.take(provider.context, supplies[index], addresses[index]));
        if (error) {
            int cleanup = trim(owners);
            return cleanup ? cleanup : error;
        }
        held |= 1u << index;
        order[count++] = index;
    }
    owners |= bit;
    return 0;
}

extern "C" int sheng_wcn_power_put(unsigned radio) {
    if (radio > SHENG_WCN_BLUETOOTH) return EINVAL;
    Guard guard;
    if (!guard) return ENOMEM;
    if (int error = providerHealth()) return error;
    const unsigned bit = 1u << radio;
    if (releasing && releasing != bit) return EBUSY;
    int error = trim(owners & ~bit);
    releasing = error ? owners & bit : 0;
    if (!error) owners &= ~bit;
    return error;
}

extern "C" unsigned sheng_wcn_power_owners(void) {
    Guard guard;
    return guard ? owners : 0;
}

bool nx_radio::wlanPowerReleased() {
    Guard guard;
    return guard && !pendingWlan && !((owners | releasing) & wlanBit) && !providerHealth();
}
