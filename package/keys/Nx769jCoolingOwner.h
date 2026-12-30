// SPDX-License-Identifier: BSD-2-Clause-Patent
// The local owner covers the cooling controller. The touch request is an
// independently checked prerequisite. It is never changed or released here.
#pragma once
#include "../drivers/Nx769jPowerContract.h"
#include "../battery/adsp/Drv2.h"
#include "Nx769jRailSense.h"
#include "Scpq.h"

namespace nx_cooling {
using nx769j_power::Drv2;
constexpr unsigned touchAddress = 0x41600;
constexpr unsigned touchMv = 3200;

// Validate the independent supply and fault indications before treating
// SCPQ's transient recheck bit as the only reason to wait.
inline bool validInput(unsigned mv, const nx769j_scpq::Snapshot &input) {
    return mv > 3600 && mv <= 4650 && input.batteryMissing() == 0 && !input.dcValid() &&
        input.plugged() == int(input.usbValid()) && input.usbinPlugged() == int(input.usbValid()) &&
        (!input.usbValid() || (!input.usbSuspended() && !input.usbinCollapse() &&
         !input.usbinOvervoltage() && !input.usbinUndervoltage() && (input.path & 3) == 2));
}

inline bool stableUsb(unsigned mv, const nx769j_scpq::Snapshot &input) {
    return input.usbValid() && !input.recheck() && validInput(mv, input);
}

template<class Device>
class Owner {
    Device &device;
    Drv2 &drv;
    bool attempted = false, claimed = false, released = false, waiting = false, retrying = false;
public:
    constexpr Owner(Device &d, Drv2 &r) : device(d), drv(r) {}

    bool awaitingInput() const { return waiting && !retrying && !attempted && !released; }
    bool beginRetry() {
        if (!awaitingInput()) return false;
        retrying = true;
        return true;
    }

    int snapshot(nx769j_power_snapshot &out) {
        waiting = false;
        out = {};
        out.version = 1;
        if (released) {
            out.owner = NX_POWER_RELEASED;
            return 1;
        }
        if (attempted && (!claimed || !device.owned())) return 0;
        if (!drv.acquire(Drv2::Monitor)) return 0;
        nx_rail_sense::Sample rail{};
        const bool match = drv.touchAddress == touchAddress && device.touch(rail) && rail.matchesTouch();
        if (!drv.release(Drv2::Monitor) || !match) return 0;
        nx769j_scpq::Snapshot input{};
        unsigned mv = 0;
        if (!device.supply(mv, input) || !validInput(mv, input)) return 0;
        // Initial battery-only boot remains valid. A USB recheck must
        // retain a valid USB source at each stage through READY.
        if (retrying && !input.usbValid()) return 0;
        if (input.recheck()) {
            waiting = !attempted && input.usbValid();
            return 0;
        }
        out.rail_count = 1;
        out.rails[0] = {touchAddress, touchMv, rail.setting, 1, 1};
        out.owner = claimed ? NX_POWER_XNU : NX_POWER_UNKNOWN;
        out.battery_valid = out.external_valid = 1;
        // The SCPQ disabled phase is conclusive. No current is measured.
        if ((input.state & 7) == 7) out.charge_state = NX_CHARGE_NOT_CHARGING;
        return 1;
    }

    int claim(uint64_t deadline) {
        if (attempted || released || !deadline) return 0;
        attempted = true;
        claimed = device.start(deadline);
        return claimed && device.owned();
    }
    int release(uint64_t deadline) {
        if (!attempted || released || !deadline || !device.stop(deadline) || device.owned()) return 0;
        released = true;
        return 1;
    }
    nx769j_power_backend backend() {
        return {this,
            [](void *p, nx769j_power_snapshot *s) { return static_cast<Owner *>(p)->snapshot(*s); },
            [](void *p, uint64_t d) { return static_cast<Owner *>(p)->claim(d); },
            [](void *p, uint64_t d) { return static_cast<Owner *>(p)->release(d); }};
    }
};
}
