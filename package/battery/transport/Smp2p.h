// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026, UniXNU contributors. All rights reserved.
// Adapted from Houji QcomSmp2p.c at 99beb10. See ../adsp/LICENSE.
#pragma once
#include <stddef.h>
#include <stdint.h>

namespace nx769j_power {
// Observe stable copies of item 443. No access to item 429 or its doorbell.
class Smp2p {
public:
    static constexpr unsigned ItemBytes = 340, MaxEntries = 16;
    static constexpr uint32_t Fatal = 1, Ready = 2, Handover = 4, StopAck = 8;
    static constexpr uint32_t SsrAck = 1, RestartDone = 1, RestartAck = 2;

    struct Event {
        bool valid, hasSlave, restart, ready;
        uint32_t value, changed;
        // Desired AP feature and flag bits only. All other AP flags belong to the owner.
        uint32_t features, ackFlags;
    };

    Event observe(const uint8_t *item, size_t size) {
        uint8_t index = MaxEntries;
        Event e = decode(item, size, index);
        if (e.valid && previous_.valid) {
            e.restart = e.features != previous_.features || e.ackFlags != previous_.ackFlags;
            if (e.hasSlave && previous_.hasSlave && index == previousIndex_ && !e.restart) {
                e.changed = e.value ^ previous_.value;
                // A high bit in the initial capture cannot date a live transition.
                e.ready = (e.value & (Fatal | Ready | StopAck)) == Ready &&
                          (previous_.ready || ((e.changed & Ready) && !(previous_.value & (Fatal | StopAck))));
            }
        }
        previousIndex_ = index;
        previous_ = e;
        return e;
    }

    bool ready() const { return previous_.ready; }

private:
    static uint32_t word(const uint8_t *p) {
        return uint32_t(p[0]) | uint32_t(p[1]) << 8 | uint32_t(p[2]) << 16 | uint32_t(p[3]) << 24;
    }

    static Event decode(const uint8_t *p, size_t size, uint8_t &index) {
        if (!p || size < ItemBytes || word(p) != 0x504d5324 || (word(p + 4) & 255) != 1 ||
            word(p + 8) != 2) return {}; // ADSP 2 to AP 0
        const uint32_t counts = word(p + 12), total = counts & 0xffff, used = counts >> 16;
        if (!total || total > MaxEntries || used > total) return {};
        Event e = {};
        e.valid = true;
        e.features = (word(p + 4) >> 8) & SsrAck;
        if (e.features && (word(p + 16) & RestartDone)) e.ackFlags = RestartAck;
        constexpr char name[] = "slave-kernel";
        for (unsigned i = 0; i < used; ++i) {
            const uint8_t *entry = p + 20 + 20 * i;
            unsigned j = 0;
            while (j < sizeof(name) && entry[j] == name[j]) ++j;
            if (j != sizeof(name)) continue;
            if (e.hasSlave) return {};
            index = uint8_t(i);
            e.hasSlave = true;
            e.value = word(entry + 16);
        }
        return e;
    }

    Event previous_ = {};
    uint8_t previousIndex_ = MaxEntries;
};
} // namespace nx769j_power
