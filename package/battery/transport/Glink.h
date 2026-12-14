// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026, UniXNU contributors. All rights reserved.
// Adapted from Houji QcomGlink.c and HoujiAdspTransport.cpp at 99beb10.
// See ../adsp/LICENSE. No access to SMEM or doorbells.
#pragma once
#include <stddef.h>
#include <stdint.h>

namespace nx769j_power {
// The first four LE words of item 478, decoded by the owner. Each direction
// can be checked separately, even if the other FIFO does not exist yet.
struct GlinkCursors {
    uint32_t txTail, txHead, rxTail, rxHead;

    constexpr bool txValid(size_t bytes) const { return fits(bytes, txTail, txHead); }
    constexpr bool rxValid(size_t bytes) const { return fits(bytes, rxTail, rxHead); }
    constexpr bool valid(size_t txBytes, size_t rxSize) const {
        return txValid(txBytes) && rxValid(rxSize);
    }
    constexpr uint32_t rxBytes(size_t bytes) const {
        return rxValid(bytes) ? used(uint32_t(bytes), rxTail, rxHead) : 0;
    }
    constexpr uint32_t txRoom(size_t bytes) const {
        if (!txValid(bytes)) return 0;
        const uint32_t free = uint32_t(bytes) - used(uint32_t(bytes), txTail, txHead);
        // Leave 8 bytes for the empty/full distinction and 16 for READ_NOTIF.
        return free > 24 ? free - 24 : 0;
    }

private:
    static constexpr bool fits(size_t bytes, uint32_t tail, uint32_t head) {
        return bytes >= 32 && bytes <= 0xffffffffu && tail < bytes && head < bytes &&
               !((bytes | tail | head) & 7);
    }
    static constexpr uint32_t used(uint32_t size, uint32_t tail, uint32_t head) {
        return head >= tail ? head - tail : size - tail + head;
    }
};
} // namespace nx769j_power
