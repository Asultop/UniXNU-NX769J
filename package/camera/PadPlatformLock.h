// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "../usb/AppsSmmuLock.h"
#include "../battery/adsp/Drv2.h"
#include "../QcomRpmh.h"

// USB takes the platform lock. Touch, ADSP and WCN reserve DRV2. Always
// take the blocking lock first, then try the nonblocking reservation.
enum class PadPlatformResource { AppsSmmu, Rpmh };
class PadPlatformGuard {
    using Drv2 = nx769j_power::Drv2;
    AppsSmmuLock lock;
    bool rpmh, reserved;
public:
    explicit PadPlatformGuard(PadPlatformResource resource)
        : rpmh(resource == PadPlatformResource::Rpmh),
          reserved(rpmh && sm8650_apps_smmu_lock && lock.ready() &&
                   nx769j_power::appsDrv2.acquire(Drv2::Camera)) {}
    ~PadPlatformGuard() {
        if (reserved) nx769j_power::appsDrv2.release(Drv2::Camera);
    }
    explicit operator bool() const {
        return sm8650_apps_smmu_lock && lock.ready() &&
               (!rpmh || (reserved && nx769j_power::appsDrv2.owned(Drv2::Camera)));
    }
    // A timed-out AMC may still be running. Leave the reservation in place.
    void quarantine() { reserved = false; }
    PadPlatformGuard(const PadPlatformGuard &) = delete;
    PadPlatformGuard &operator=(const PadPlatformGuard &) = delete;
};

namespace nx769j {
// The platform must keep shared votes and route ownership for the lifetime
// of the driver. An idle TCS or a cmd-db address cannot establish either.
struct CameraGrant {
    // mxc, mmcx, mx, MM1, MM0. The provider owns these floors and the
    // camera clock tree, both CCI masters and the selected TLMM pins.
    bool (*owned)(const uint32_t *addresses, const uint32_t *floors, bool capture);
    // Prior AP requests for ldom5, ldom1 and ldoi2 respectively.
    struct Rail { uint32_t address, mv, enabled; } prior[3];
    // Optional permanent AP handoff of all camera and EEPROM clients on
    // ldom5 and ldom1. Only this owner may retain their fixed voltage votes
    // with enable cleared. Never use this policy for the adjustable PHY rail.
    bool (*exclusiveFixed)(const uint32_t *ldo) = nullptr;

    bool ready(const uint32_t *addresses, const uint32_t *floors,
               const uint32_t *ldo, bool capture) const {
        if (!owned || !addresses || !floors || !ldo) return false;
        for (unsigned i = 0; i < (capture ? 3u : 2u); ++i) {
            if ((ldo[i] & 0xffff000fu) != 0x40000u) return false;
            for (unsigned j = 0; j < i; ++j) if (ldo[i] == ldo[j]) return false;
        }
        if (!owned(addresses, floors, capture)) return false;
        if (exclusiveFixed && !exclusiveFixed(ldo)) return false;
        for (unsigned i = 0; i < (capture ? 3u : 2u); ++i) {
            const Rail &rail = prior[i];
            if (exclusiveFixed && i < 2) {
                if (!ldo[i] || rail.address || rail.mv || rail.enabled) return false;
                continue;
            }
            if (!rail.address || rail.address != ldo[i] || rail.enabled) return false;
            // Android regulator_summary: ldom5 and ldom1 are fixed, ldoi2
            // has an 880..912 mV range. Zero is an explicit empty request.
            if (rail.mv && (i == 0 ? rail.mv != 1800 : i == 1 ? rail.mv != 1104 :
                            (rail.mv < 880 || rail.mv > 912))) return false;
        }
        return true;
    }
};

// The IFE may use one 0x20 mask or two exact stream entries. Reject broader
// masks and overlapping routes, even when the first match looks correct.
template<class Read>
unsigned ifeRoutes(unsigned count, Read read) {
    unsigned mask = 0;
    if (!count || count > 128) return 0;
    for (unsigned i = 0; i < count; ++i) {
        const uint32_t smr = read(0x800u + 4u * i);
        if (!(smr & 0x80000000u)) continue;
        const unsigned id = smr & 0x7fffu, wildcard = (smr >> 16) & 0x7fffu;
        for (unsigned s = 0; s < 2; ++s) {
            const unsigned sid = 0x800u + s * 0x20u;
            if ((id ^ sid) & ~wildcard) continue;
            if ((mask & (1u << s)) || (wildcard & ~0x20u)) return 0;
            if (((read(0xc00u + 4u * i) >> 16) & 3u) != 1u) return 0;
            mask |= 1u << s;
        }
    }
    return mask;
}

// DRV2 v3.2. Only the disabled command words at active TCS2 are borrowed.
// Bus reads/writes use offsets from the DRV base and ordered I/O.
template<class Bus>
struct CameraVotes {
    Bus &bus;
    static constexpr unsigned tcs = 0xd00, slot = 2, bit = 1u << slot;
    static constexpr unsigned base = tcs + slot * 672, ctl = base + 0x24;
    static constexpr unsigned mode = 1u << 16, trigger = 1u << 24;
    static constexpr unsigned maxPolls = 2000;

    bool available(unsigned mask = 0) {
        if (bus.read(0) != 0x30200 || (bus.read(tcs + 4) & 7)) return false;
        for (unsigned i = 0; i < 3; ++i) {
            const unsigned at = tcs + i * 672;
            if (bus.read(at + 0x28) != 1 || bus.read(at + 0x2c) != (i == slot ? mask : 0))
                return false;
        }
        return !(bus.read(tcs + 4) & 7) && !(bus.read(ctl) & ~mode);
    }

    bool issue(const uint32_t (&addresses)[2], const uint32_t (&values)[2]) {
        PadPlatformGuard guard(PadPlatformResource::Rpmh);
        if (!guard || !available()) return false;
        const auto layout = qcom_rsc_layout(bus.read(0));
        QcomRpmhWrite ops[12], finish[3];
        if (qcom_rpmh_active_request(&layout, slot, addresses, values, 2, ops, 12) != 12 ||
            qcom_rpmh_finish(&layout, slot, finish, 3) != 3) return false;
        const unsigned before = bus.read(tcs);
        unsigned saved[10]{};
        // ops[1] clears a pending IRQ. Never clear an inherited event.
        if (before == ~0u || bus.read(ctl - 4) > 0xffff) return false;
        for (unsigned i = 0; i < 10; ++i) {
            if (i == 1) continue;
            saved[i] = bus.read(tcs + ops[i].offset);
            if (saved[i] == ~0u) return false;
        }
        if (!available() || bus.read(tcs) != before || !guard) return false;
        for (unsigned i = 0; i < 10; ++i)
            if (i != 1 && bus.read(tcs + ops[i].offset) != saved[i]) return false;

        auto set = [&](unsigned at, unsigned value) {
            if (!guard) return false;
            bus.write(at, value);
            return bus.read(at) == value;
        };
        auto fail = [&]() { guard.quarantine(); return false; };
        auto programmed = [&]() {
            for (unsigned i = 2; i <= 9; ++i)
                if (bus.read(tcs + ops[i].offset) != ops[i].value) return false;
            return bus.read(tcs) == (before | bit) && guard;
        };
        for (unsigned i = 0; i < 10; ++i)
            if (i != 1 && !set(tcs + ops[i].offset, ops[i].value)) return fail();
        if (!set(tcs, before | bit) || !set(ctl, mode) || !available(3) ||
            bus.read(ctl) != mode || !programmed()) return fail();
        bus.write(ctl, mode | trigger);
        for (unsigned n = 0; n < maxPolls; ++n) {
            const unsigned pending = bus.read(tcs + 4);
            if (!guard || bus.read(0) != 0x30200 || (pending & (7u & ~bit))) return fail();
            if ((pending & bit) && bus.read(ctl + 4) == 1 &&
                (bus.read(base + 0x40) & ~1u) == 0x10100 &&
                (bus.read(base + 0x58) & ~1u) == 0x10100) {
                if (!programmed() || (bus.read(ctl) & ~trigger) != mode ||
                    !set(ctl, mode) || !set(tcs + finish[1].offset, finish[1].value) ||
                    !set(tcs + finish[2].offset, finish[2].value) || bus.read(ctl + 4) != 1 ||
                    (bus.read(tcs + 4) & 7) != bit || !guard) return fail();
                bus.write(tcs + finish[0].offset, finish[0].value);
                if (!available()) return fail();
                for (unsigned i = 10; i-- > 0;)
                    if (i != 1 && !set(tcs + ops[i].offset, saved[i])) return fail();
                if (!set(tcs, before) || !available() || !guard) return fail();
                return true;
            }
            bus.delay();
        }
        return fail();
    }
};
} // namespace nx769j

// Register once before starting the camera. No grant means read-only preflight.
bool nx769j_camera_grant(const nx769j::CameraGrant &grant);
