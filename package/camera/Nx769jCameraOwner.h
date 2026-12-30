// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "../battery/adsp/CmdDb.h"

namespace nx769j {
// Both NX769J AOP releases agree. Matching the database identifies a
// resource. It says nothing about the active vote of any particular DRV.
inline bool cameraResource(const volatile uint32_t *base, const char (&name)[9],
                           unsigned index, uint32_t address) {
    nx769j_power::CmdDb db{base, 0};
    nx769j_power::Resource resource{};
    nx769j_power::BcmAux aux{};
    constexpr uint32_t expected[] = {0x300a0, 0x30080, 0x30010, 0x5002c, 0x50028};
    const unsigned slave = index < 3 ? 3 : index < 5 ? 5 : 4;
    if (!db.find(name, slave, resource, slave == 5 ? &aux : nullptr) ||
        resource.address != address || (address & 3u)) return false;
    // A VRM entry must identify the base. +4 and +8 are the enable and
    // mode registers of the same resource, not independent supply IDs.
    if (slave == 4) return index < 8 && (address & 0xffff000fu) == 0x40000u;
    if (expected[index] != address) return false;
    if (slave == 3) return resource.count > 5 && resource.levels[5] == 256;
    return aux.unit == 2350000 && aux.width == 64 && aux.vcd == 4;
}

// The HLOS MM1 voter uses enable_mask=1. MM0 has two 32-byte channels
// and a numeric vote. Capture requires at least the CPAS default real-time
// 2 GB/s request, normalized as in bcm-voter.c. These values go to the
// shared floor owner for aggregation, never directly to the active TCS.
constexpr uint32_t cameraMm1 = 0x60000001;
constexpr uint32_t cameraMm0 = 0x60000000 | ((2000000000u / 2350000u) << 14) |
                               (4000000000u / 2350000u);

struct CameraSupply {
    unsigned mv = 0, enable = 0, status = 0;

    template<class Read>
    bool sample(Read read, unsigned ppid) {
        uint8_t type = 0, value[2]{}, en = 0, st = 0;
        if (read(ppid, 4, &type, 1) != 1 || type != 4 ||
            read(ppid, 8, &st, 1) != 1 || st == 0xff ||
            read(ppid, 0x40, value, 2) != 2 ||
            read(ppid, 0x46, &en, 1) != 1 || (en & ~0x80u)) return false;
        mv = value[0] | (unsigned(value[1]) << 8);
        enable = en;
        status = st;
        return true;
    }

    // Tiro OCP notifier PPIDs, in command DB order followed by ldoi3.
    // PMIC status and programmed voltage are independent observations,
    // never a source for prior AP votes or a voltage to replay.
    template<class Read>
    bool stable(Read read, unsigned index) {
        constexpr unsigned ppids[] = {0xc44, 0xc40, 0x8c2, 0x8c3};
        CameraSupply second{};
        return index < 4 && sample(read, ppids[index]) && second.sample(read, ppids[index]) &&
               mv == second.mv && enable == second.enable && status == second.status;
    }

    bool matches(unsigned index, bool on, unsigned phyTarget = 0) const {
        if (enable != (on ? 128u : 0u) || (status & 128u) != enable) return false;
        switch (index) {
            case 0: return mv == 1800;
            case 1: return mv == 1104;
            case 2: return mv >= 880 && mv <= 912 && (!on || mv == phyTarget);
            case 3: return on && mv == 1200;
            default: return false;
        }
    }
};

struct CameraOwner {
    static constexpr unsigned kRearResetPin = 5u;
    static constexpr unsigned kFrontResetPin = 9u;
    static constexpr unsigned kResetPins = (1u << kRearResetPin) | (1u << kFrontResetPin);

    struct PinSample { uint32_t cfg = 0, io = 0; };
    struct SavedReset { uint32_t cfg = 0, io = 0; bool saved = false; };
    unsigned gccBusy = 0, pinsBusy = 0, supplyMask = 0;
    unsigned mv[4]{};
    uint32_t resetClaimable = 0, resetAuthorized = 0, resetHeld = 0;
    PinSample pins[12]{};
    SavedReset savedReset[12]{};

    template<class Read>
    void supplies(Read read) {
        supplyMask = 0;
        for (unsigned i = 0; i < 4; ++i) {
            CameraSupply rail{};
            const bool ok = rail.stable(read, i);
            mv[i] = ok ? rail.mv : 0;
            if (ok && rail.matches(i, i == 3)) supplyMask |= 1u << i;
        }
    }

    bool ready(bool capture) const {
        const unsigned mask = capture ? 15u : 3u;
        return !gccBusy && !pinsBusy &&
               (resetAuthorized & kResetPins) == kResetPins &&
               (supplyMask & mask) == mask;
    }

    // A board owner grants reset ownership only after cold inspection. Unsafe
    // or changed pins remain busy, and the grant cannot cover an unobserved bit.
    bool authorizeResets(unsigned mask = kResetPins) {
        if ((mask & kResetPins) != mask || (resetClaimable & mask) != mask) return false;
        resetAuthorized |= mask;
        return true;
    }

    bool resetClaimed(unsigned idx) const {
        return idx < 12 && (resetHeld & (1u << idx));
    }

    // NX789J saves reset state and takes APPS eGPIO ownership only for the
    // duration of one sensor cycle. Taking it is limited to the two board reset
    // pins, a GPIO-function pin and an unchanged post-inspection state.
    template<class Read, class Write>
    bool acquireReset(unsigned idx, Read read, Write write) {
        if (idx != kRearResetPin && idx != kFrontResetPin) return false;
        const uint32_t bit = 1u << idx;
        if (!(resetAuthorized & bit) || !(resetClaimable & bit)) return false;
        const uint32_t cfg = read(0), io = read(4);
        if (cfg == UINT32_MAX || io == UINT32_MAX || (io & ~3u) ||
            ((cfg >> 2) & 15u) != 0u || (cfg & 0x1800u) == 0x1000u)
            return false;
        if (resetHeld & bit) {
            const auto &saved = savedReset[idx];
            return saved.saved && (cfg & 0x1800u) == ((saved.cfg & 0x800u) ? 0x1800u : 0u);
        }
        // Bit zero is the sampled input. The output latch and the eGPIO
        // owner must still match the authorized cold inspection.
        if (cfg != pins[idx].cfg || ((io ^ pins[idx].io) & 2u)) return false;

        savedReset[idx] = {cfg, io, true};
        if ((cfg & (1u << 11)) && !(cfg & (1u << 12))) {
            const uint32_t claimed = cfg | (1u << 12);
            if (!write(0, claimed) || read(0) != claimed) {
                // The failed claim may already have changed ownership. Restore
                // immediately. If that also fails, retain savedReset/resetHeld so
                // the caller's power-failure path can retry releaseReset().
                const bool restored = write(0, cfg) && read(0) == cfg;
                if (!restored) resetHeld |= bit;
                else savedReset[idx] = {};
                return false;
            }
        }
        resetHeld |= bit;
        return true;
    }

    template<class Read, class Write>
    bool releaseReset(unsigned idx, Read read, Write write) {
        if (idx != kRearResetPin && idx != kFrontResetPin) return false;
        const uint32_t bit = 1u << idx;
        if (!(resetHeld & bit)) return true;
        const SavedReset saved = savedReset[idx];
        if (!saved.saved) return false;
        const uint32_t cfg = read(0), io = read(4);
        if (cfg == UINT32_MAX || (io & ~3u) || ((cfg >> 2) & 15u)) return false;
        if (cfg != saved.cfg || ((io ^ saved.io) & 2u)) {
            if ((cfg & 0x1800u) != ((saved.cfg & 0x800u) ? 0x1800u : 0u)) return false;
            // Restore and confirm the output latch before relinquishing
            // APPS ownership. The input level can lag or change independently.
            if (!write(4, saved.io & 2u)) return false;
            const uint32_t restored = read(4);
            if ((restored & ~3u) || ((restored ^ saved.io) & 2u) ||
                !write(0, saved.cfg) || read(0) != saved.cfg) return false;
        }
        resetHeld &= ~bit;
        savedReset[idx] = {};
        return true;
    }

    // GCC and CCI pins must already be idle. GPIO3/GPIO7 are deferred because
    // their high reset state is valid until this owner saves and drives them.
    template<class Gcc, class Pin>
    void cold(Gcc gcc, Pin pin) {
        gccBusy = pinsBusy = 0;
        resetClaimable = resetAuthorized = 0;
        for (unsigned i = 0; i < 6; ++i) {
            const unsigned v = gcc(i);
            if (v == ~0u || (i >= 2 && (v & 0x80000001u) != 0x80000000u))
                gccBusy |= 1u << i;
        }
        for (unsigned i = 0; i < 12; ++i) {
            const uint32_t cfg = pin(i, 0), io = pin(i, 4);
            pins[i] = {cfg, io};
            const unsigned fn = (cfg >> 2) & 15u;
            const bool valid = cfg != UINT32_MAX && io != UINT32_MAX && !(io & ~3u);
            if (i == kRearResetPin || i == kFrontResetPin) {
                if (!valid || fn != 0u || (cfg & 0x1800u) == 0x1000u)
                    pinsBusy |= 1u << i;
                else
                    resetClaimable |= 1u << i;
                continue;
            }
            const bool clockOrBus = i <= 4 || i == 8;
            if (!valid || ((cfg & 0x1800u) == 0x0800u) || fn > unsigned(clockOrBus) ||
                ((cfg & 0x200u) && (clockOrBus || (io & 2u))))
                pinsBusy |= 1u << i;
        }
    }
};
} // namespace nx769j
