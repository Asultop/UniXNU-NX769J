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
    return address && !(address[0] & 1u) && (address[0] || address[1] || address[2] ||
                                 address[3] || address[4] || address[5]);
}

// The primary handler may race a worker drain. It never waits on the
// worker, and a failed mask cannot turn into an unmask on the next pump.
class UartInterrupt {
    static constexpr unsigned Pending = 1, Fault = 2;
    unsigned state = 0;
public:
    void interrupt(int maskResult) {
        __atomic_fetch_or(&state, maskResult ? Fault : Pending, __ATOMIC_RELEASE);
    }
    bool healthy() const {
        return !(__atomic_load_n(&state, __ATOMIC_ACQUIRE) & Fault);
    }
    template<class Mask>
    bool resume(Mask mask, bool starting = false) {
        const auto old = __atomic_fetch_and(&state, ~Pending, __ATOMIC_ACQ_REL);
        if (old & Fault) return false;
        if ((starting || (old & Pending)) && mask(false)) {
            __atomic_fetch_or(&state, Fault, __ATOMIC_RELEASE);
            return false;
        }
        return healthy();
    }
    // Only the worker resets a failed session. Its peripheral interrupt
    // sources must be disabled before the final GIC mask request.
    template<class Mask>
    bool park(Mask mask) {
        if (mask(true)) {
            __atomic_fetch_or(&state, Fault, __ATOMIC_RELEASE);
            return false;
        }
        __atomic_store_n(&state, 0u, __ATOMIC_RELEASE);
        return true;
    }
};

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
