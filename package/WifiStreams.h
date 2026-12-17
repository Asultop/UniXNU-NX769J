// SPDX-License-Identifier: BSD-2-Clause-Patent
// Passive trace of the legacy SMR walk in ShengUfs. No MMIO interface.
#pragma once
#include <stdint.h>

namespace nx_radio {
// Keep the first route for diagnosis. More than one hit is ambiguous.
struct Route {
    unsigned hits, slot, bank, type, mask;

    void add(unsigned index, unsigned cb, unsigned kind, unsigned bits) {
        if (hits++ != 0) return;
        slot = index;
        bank = kind == 0 ? cb : 0;
        type = kind;
        mask = bits;
    }
};

struct Streams {
    Route usb, ipa;
    unsigned groups, seen, valid, matches, masked, multiple, context, bypass, fault;
    unsigned banks, pending, mask, ufsSlot, ufsBank;
    bool bad, waiting, hadUfs;

    void observe(unsigned reg, uint32_t value) {
        // Each bank retry starts a new walk. Never merge a rejected prefix.
        if (reg == 0x20) {
            *this = {};
            groups = value & 255;
            bad = !groups || groups > 128 || !(value & (1u << 27)) || !(value & (1u << 30));
            return;
        }
        if (bad || !groups) return;
        if (reg == 0x24) {
            banks = value & 255;
            bad = !banks || banks > 128 || (value >> 31) || seen;
            return;
        }
        if (reg < 0x800 || reg >= 0x1000) return;
        if (value == UINT32_MAX || !banks) { bad = true; return; }
        if (!waiting) {
            if (reg != 0x800 + 4 * seen || seen >= groups) { bad = true; return; }
            ++seen;
            if (!(value >> 31)) return;
            waiting = true;
            mask = (value >> 16) & 0x7fff;
            // Same 16-bit comparison as the pinned legacy UFS planner.
            constexpr unsigned ids[] = {0x1400, 0x1401, 0x423, 0x60, 0x40, 0x4a0};
            pending = 0;
            for (unsigned j = 0; j < sizeof(ids) / sizeof(*ids); ++j)
                if (!((value ^ ids[j]) & 0xffff & ~mask)) pending |= 1u << j;
            return;
        }
        if (reg != 0xc00 + 4 * (seen - 1)) { bad = true; return; }
        waiting = false;
        ++valid;
        if (!pending) return;
        unsigned type = (value >> 16) & 3, bank = value & 255;
        if (type == 3 || (type == 0 && bank >= banks)) { bad = true; return; }
        if (pending & 16) usb.add(seen - 1, bank, type, mask);
        if (pending & 32) ipa.add(seen - 1, bank, type, mask);
        if (pending & 8) {
            if (hadUfs || mask || type) { bad = true; return; }
            hadUfs = true;
            ufsSlot = seen - 1;
            ufsBank = bank;
        }
        unsigned radio = pending & 7;
        multiple |= matches & radio;
        matches |= radio;
        if (mask) masked |= radio;
        if (type == 0) context |= radio;
        else if (type == 1) bypass |= radio;
        else fault |= radio;
    }
    // Called only after the storage owner verifies its normal SMR/S2CR readback.
    bool complete(unsigned slot, unsigned bank, bool reuse) const {
        return !bad && !waiting && groups && seen == groups && slot < groups && bank < banks &&
               hadUfs == reuse && (!reuse || (ufsSlot == slot && ufsBank == bank));
    }
};
} // namespace nx_radio
