// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stddef.h>
#include <stdint.h>

namespace nx769j_bt {
constexpr uint32_t kBootBaud = 115200;
constexpr uint32_t kRunBaud = 3200000;

inline bool allowStart(unsigned active, bool survey, bool wifiSurvey, bool generic) {
    return active == 1 && !survey && !wifiSurvey && !generic;
}

inline bool validAddress(const uint8_t *address) {
    return !(address[0] & 1u) && (address[0] || address[1] || address[2] ||
                                 address[3] || address[4] || address[5]);
}

// RX_LAST_BYTE_VALID is zero for a full final word. Retain the exact suffix
// when the protocol executor cannot deliver a frame to the native socket.
struct RxWord {
    uint8_t bytes[4];
    unsigned offset, length;

    bool load(uint32_t status, uint32_t word) {
        const unsigned count = status & 0x1ffffffu;
        if (offset != length || !count) return false;
        const unsigned tail = count == 1 && (status >> 31) ? (status >> 28) & 7u : 0;
        if (tail > 4) return false;
        offset = 0;
        length = tail ? tail : 4;
        for (unsigned i = 0; i < length; ++i) bytes[i] = uint8_t(word >> (i * 8));
        return true;
    }

    template<class Consume>
    bool flush(Consume consume) {
        if (offset < length) offset += consume(bytes + offset, length - offset);
        return offset == length;
    }
};
} // namespace nx769j_bt
