// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jWcnPower.h"
#include "QcomRpmh.h"
#ifdef KERNEL
#include <IOKit/IOLocks.h>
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

int checked(int error) { return error < 0 ? EIO : error; }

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
    return 0;
}
} // namespace

int nx_radio::bindWcnPower(const WcnProvider &candidate, const uint8_t *db, size_t bytes) {
    if (!candidate.preflight || !candidate.take || !candidate.drop || !db || bytes != CmdDbSize)
        return EINVAL;
    if (candidate.wlan) {
        unsigned seen = 0;
        for (unsigned i : candidate.wlanOrder) {
            if (i >= 8 || (seen & (1u << i))) return EINVAL;
            seen |= 1u << i;
        }
    }
    Guard guard;
    if (!guard) return ENOMEM;
    if (provider.take) return EBUSY;
    for (unsigned i = 0; i < 8; ++i) {
        QcomRpmhResource rail{};
        if (qcom_cmd_db_find(db, bytes, supplies[i].key, &rail) != QcomRpmhOk ||
            (rail.address & 3) || ((rail.address >> 16) & 7) != 4) return ENXIO;
        for (unsigned j = 0; j < i; ++j) {
            // VRM voltage, enable and mode must not alias another resource.
            const uint32_t prior = addresses[j];
            if ((prior < rail.address ? rail.address - prior : prior - rail.address) < 12)
                return ENXIO;
        }
        addresses[i] = rail.address;
    }
    provider = candidate;
    return 0;
}

extern "C" int sheng_wcn_power_get(unsigned radio) {
    if (radio > SHENG_WCN_BLUETOOTH) return EINVAL;
    Guard guard;
    if (!guard) return ENOMEM;
    const unsigned bit = 1u << radio;
    if (!provider.take || (bit == wlanBit && !provider.wlan)) return ENXIO;
    if (releasing & bit) return EBUSY;
    if (owners & bit) return 0;
    if (releasing) return EBUSY;
    // Finish any failed rollback before granting a new lease.
    if (int error = trim(owners)) return error;
    if (int error = checked(provider.preflight(provider.context, radio, held))) return error;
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
