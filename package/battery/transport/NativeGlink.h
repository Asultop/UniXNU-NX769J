// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026, UniXNU contributors. All rights reserved.
// Native SMEM framing adapted from Houji QcomGlink.c at 99beb10. See ../adsp/LICENSE.
#pragma once
#include "Glink.h"

namespace nx769j_power {
// Borrowed for one call. Both the cursors and the bytes must be a stable snapshot.
struct GlinkRx {
    const uint8_t *data;
    size_t size;
    uint32_t tail, head;
};

namespace glink {
enum Command : uint16_t {
    Version = 0, VersionAck = 1, Open = 2, Close = 3, OpenAck = 4, Intent = 5, Done = 6,
    IntentRequest = 7, IntentAck = 8, Data = 9, CloseAck = 11, Continuation = 12,
    ReadNotif = 13, DoneReuse = 14, Signals = 15
};
constexpr uint32_t Reuse = 1;

inline void put(uint8_t *p, uint32_t v) {
    for (unsigned i = 0; i < 4; ++i) p[i] = uint8_t(v >> (8 * i));
}

// Decode one command without changing the snapshot. Check the aligned extent
// against the FIFO (including its empty slot) before reading variable fields.
class Frame {
public:
    enum class Status { Complete, Incomplete, Corrupt };
    uint16_t cmd, cid;
    uint32_t param, bytes, chunk, left;

    Status peek(GlinkRx rx) {
        const GlinkCursors c{0, 0, rx.tail, rx.head};
        // The peer sizes item 480 independently. Bound it by the entire board
        // SMEM window, not the AP's allocation for item 479.
        if (!rx.data || !c.rxValid(rx.size) || rx.size > 0x200000) return Status::Corrupt;
        const uint32_t available = c.rxBytes(rx.size);
        if (available < 8) return Status::Incomplete;
        rx_ = rx;
        const uint32_t first = word(0);
        cmd = uint16_t(first);
        cid = uint16_t(first >> 16);
        param = word(4);
        bytes = 8;
        const uint32_t limit = uint32_t(rx.size) - 8;
        switch (cmd) {
        case Open: {
            const uint32_t length = param & 0xffff; // Upper bits carry the priority.
            if (length < 2 || length > limit - 8) return Status::Corrupt;
            bytes += align(length);
            if (bytes > available) return Status::Incomplete;
            if (byte(8 + length - 1)) return Status::Corrupt;
            break;
        }
        case Intent:
            if (!param || param > (limit - 8) / 8) return Status::Corrupt;
            bytes += param * 8;
            break;
        case Data:
        case Continuation:
            if (available < 16) return Status::Incomplete;
            chunk = word(8);
            left = word(12);
            if (!chunk || chunk > limit - 16) return Status::Corrupt;
            bytes = 16 + align(chunk);
            break;
        case Version: case VersionAck: case Close: case OpenAck: case CloseAck:
        case Done: case DoneReuse: case IntentRequest: case IntentAck: case ReadNotif: case Signals:
            break;
        default:
            return Status::Corrupt; // No known extent to skip.
        }
        return bytes <= available ? Status::Complete : Status::Incomplete;
    }

    // Access only within the complete command returned by peek().
    uint8_t byte(uint32_t offset) const {
        const uint32_t at = rx_.tail + offset;
        return rx_.data[at < rx_.size ? at : at - rx_.size];
    }
    uint32_t word(uint32_t offset) const {
        return uint32_t(byte(offset)) | uint32_t(byte(offset + 1)) << 8 |
               uint32_t(byte(offset + 2)) << 16 | uint32_t(byte(offset + 3)) << 24;
    }

private:
    static uint32_t align(uint32_t count) { return (count + 7) & ~7u; }
    GlinkRx rx_;
};
} // namespace glink
} // namespace nx769j_power
