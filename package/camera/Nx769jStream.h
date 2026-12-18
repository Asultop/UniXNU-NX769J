// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "PadCamera.h"

namespace nx769j {

// Lite88x WM0 is RDI0, completion group 1. A CSID EOF alone does not
// establish that the bus has finished writing the destination buffer.
inline bool rdi0Done(uint32_t busIrq)
{
    return busIrq != UINT32_MAX && (busIrq & 2u);
}

inline bool freshFrame(uint32_t seq, uint32_t previous, uint32_t slot)
{
    return seq && seq != previous && slot == ((seq - 1u) & 1u);
}

constexpr uint32_t maxPayload = 65536u;
struct UvcFrame {
    uint32_t offset = kOpdCamOutYuy2Bytes;
    uint32_t pts = 0;
    uint8_t fid = 0;

    bool empty() const { return offset == kOpdCamOutYuy2Bytes; }
    void begin(uint32_t timestamp) {
        offset = 0;
        pts = timestamp;
        fid ^= 1u;
    }

    // Each port retains its own frame until a complete final transfer.
    template<class Buffer>
    uint32_t send(Buffer *buffer, uint32_t length, const uint8_t *pixels, uint16_t sof) {
        if (!buffer || !pixels || empty() || length <= 12u) return 0;
        const uint32_t limit = (length < maxPayload ? length : maxPayload) - 12u;
        const uint32_t left = kOpdCamOutYuy2Bytes - offset;
        const uint32_t count = left < limit ? left : limit;
        uint8_t hdr[12]{};
        hdr[0] = 12;
        hdr[1] = uint8_t(fid | 0x8cu | (count == left ? 2u : 0u));
        __builtin_memcpy(hdr + 2, &pts, 4);
        __builtin_memcpy(hdr + 6, &pts, 4);
        __builtin_memcpy(hdr + 10, &sof, 2);
        if (buffer->writeBytes(0, hdr, 12) != 12 ||
            buffer->writeBytes(12, pixels + offset, count) != count) return 0;
        offset += count;
        return count + 12u;
    }
};

} // namespace nx769j
