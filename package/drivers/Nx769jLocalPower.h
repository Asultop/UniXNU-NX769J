// SPDX-License-Identifier: BSD-2-Clause-Patent
// Read-only, single-cell fallback for the resident power-source service.
#pragma once
#include "../keys/Scpq.h"
#include "../battery/Nx769jBatteryPolicy.h"
#include "Nx769jVoltageHold.h"

namespace nx_local_power {
// SID7 is a local voltage channel. Keep the conservative low-voltage bands
// and interpolate only the normal part of the existing board estimate.
inline unsigned estimate(unsigned mv) {
    if (mv > 4650) return 100;
    return unsigned(nx769j_battery_voltage_curve(int32_t(mv * 1000), mv > 3550));
}

struct Reading {
    unsigned cellMv, percent, phase;
    bool external, capable, charging;

    bool matches(const Reading &other) const {
        return cellMv == other.cellMv && percent == other.percent && phase == other.phase &&
               external == other.external && capable == other.capable && charging == other.charging;
    }
};

enum Update { Hold, Publish, Withdraw };

// One producer. Feed a fresh SID7 sample taken between the two SCPQ reads.
// Never use the historical QBG values, a current limit, or a cached BCL code.
struct Window {
    unsigned cells[3], count, cursor, misses;
    uint64_t lastPoll;
    VoltageHold hold;
    bool live, timed;
    Reading last;

    Update incomplete() {
        if (misses < 3) ++misses;
        // Retain a voltage-only estimate for two missed polls. Never
        // carry a positive charging or charge-capable flag across a gap.
        if (!live || (misses < 3 && !last.capable && !last.charging)) return Hold;
        live = false;
        return Withdraw;
    }

    Update missing() {
        count = cursor = 0;
        hold.reset();
        return incomplete();
    }

    // The SID7 read precedes QBG, the closing SCPQ snapshot and console
    // output. Delivery time bounds its age and cannot refresh its timestamp.
    Update receive(unsigned mv, const nx769j_scpq::Snapshot *power,
                   uint64_t sampledNs, uint64_t deliveredNs) {
        if (!sampledNs || deliveredNs < sampledNs || deliveredNs-sampledNs >= 1000000000ULL)
            return accept(0, nullptr, deliveredNs);
        return accept(mv, power, sampledNs);
    }

    Update accept(unsigned mv, const nx769j_scpq::Snapshot *power, uint64_t nowNs) {
        if (timed && nowNs <= lastPoll) return missing();
        if (timed && nowNs - lastPoll >= 2 * VoltageHold::Period) {
            // Rebuild the median after a skipped poll. At three periods
            // withdraw the stale publication even if a new sample arrives.
            count = cursor = 0;
            hold.reset();
            if (live && nowNs - lastPoll >= 3 * VoltageHold::Period) misses = 2;
        }
        timed = true;
        lastPoll = nowNs;
        if (!power || power->batteryMissing() != 0 || power->recheck() ||
            mv < 3000 || mv > 4650 || power->dcValid()) return missing();
        const bool usb = power->usbValid();
        if (power->plugged() != int(usb) || power->usbinPlugged() != int(usb) ||
            (usb && ((power->path & 3) != 2 || power->usbinOvervoltage() ||
                     power->usbinUndervoltage() || power->usbinCollapse()))) return missing();

        cells[cursor] = mv;
        cursor = (cursor + 1) % 3;
        if (count < 3) ++count;
        if (count < 3) return live ? incomplete() : Hold;
        misses = 0;
        unsigned a = cells[0], b = cells[1], c = cells[2];
        if (a > b) { unsigned tmp = a; a = b; b = tmp; }
        const unsigned median = b < c ? b : (a > c ? a : c);
        const unsigned phase = power->state & 7;
        const bool capable = usb && !power->usbSuspended() && power->commandEnabled() == 1 &&
                             phase >= 1 && phase <= 5;
        const bool charge = capable && phase != 5;
        // Keep critical voltage and source state independent of the normal
        // percentage delay. A new charging state starts a fresh interval.
        unsigned percent = estimate(median);
        if (!live || median <= 3550 || percent == last.percent) {
            hold.reset();
        } else {
            if (last.external != usb || last.capable != capable || last.phase != phase)
                hold.reset();
            percent = hold.filter(last.percent, percent, estimate(mv), nowNs);
        }
        Reading next = {median, percent, phase, usb, capable, charge};
        if (live && next.matches(last)) return Hold;
        last = next;
        live = true;
        return Publish;
    }
};
}
extern "C" void nx769j_local_power_sample(unsigned cellMv, const nx769j_scpq::Snapshot *power,
                                          uint64_t sampledNs);
