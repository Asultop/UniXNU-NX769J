// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026, UniXNU contributors. All rights reserved.
// Adapted from UniXNU-houji-lonzzi 99beb10, HoujiBattmgr.c/.h and HoujiBattery.cpp.
// License: LICENSE. NX769J wire layout: docs/official-vendor-drivers.md.
#pragma once
#include <stddef.h>
#include <stdint.h>

namespace nx769j_power {
// Serialize calls on the GLINK consumer. Tag packets with the generation and
// monotonic time at ingress, not when drained. Process events in time order.
class Battmgr {
public:
    enum Field : unsigned {
        Capacity, Present, Status, UsbOnline, Voltage, Temperature, Current,
        Charge, Full, Design, Cycles, Fields
    };
    // Next permits one GET. Done closes the cycle. Check fresh() for a usable sample.
    enum class Result { Ignored, Next, Done, Reconnect, Notification };
    static constexpr size_t RequestBytes = 24;
    static constexpr uint64_t TimeoutMs = 2000;
    static constexpr uint64_t FreshMs = 15000;
    static constexpr uint32_t Required = (1u << Capacity) | (1u << Present) |
                                         (1u << Status) | (1u << UsbOnline);

    // Numeric power_supply properties. Only capacity (%) and temperature
    // (0.1 C) change units. Keep voltage in uV and signed current in uA.
    // No healthd cache, fast-capacity override or inferred charge direction.
    struct Supply {
        uint32_t valid;
        int32_t value[Fields];
        bool has(Field field) const { return field < Fields && (valid & (1u << field)); }
    };

    struct Sample {
        uint64_t sampledMs;
        uint32_t valid;
        int32_t value[Fields];  // Only fields marked valid have a reading.

        bool has(Field field) const { return field < Fields && (valid & (1u << field)); }

        // The caller owns the authenticated epoch. Recheck the age on a
        // copied result too, after the original channel has been retired.
        bool supply(uint64_t nowMs, Supply &out) const {
            out = {};
            if (nowMs < sampledMs || nowMs - sampledMs > FreshMs || (valid & Required) != Required)
                return false;
            for (unsigned i = 0; i < Fields; ++i) {
                if (!has(Field(i))) continue;
                const auto v = value[i];
                if (v < properties[i].minimum || v > properties[i].maximum) {
                    if (Required & (1u << i)) { out = {}; return false; }
                    continue;
                }
                if (i == Capacity) out.value[i] = (v + 50) / 100;
                else if (i == Temperature) out.value[i] = (v + (v > 0 ? 5 : -5)) / 10;
                else out.value[i] = v;
                out.valid |= 1u << i;
            }
            return true;
        }
    };

    // Each channel opening gets a strictly increasing, nonzero generation.
    bool connect(uint64_t generation) {
        if (generation <= generation_) return false;
        *this = {};
        generation_ = generation;
        state_ = State::Idle;
        return true;
    }

    // Also use this on a failed send. Retain the generation to reject replay.
    void disconnect(uint64_t generation) {
        if (generation != generation_) return;
        state_ = State::Offline;
        sample_ = {};
        pending_ = {};
    }

    bool begin(uint64_t generation) {
        if (generation != generation_ || state_ != State::Idle) return false;
        pending_ = {};
        cursor_ = 0;
        state_ = State::Ready;
        return true;
    }

    // Call after begin() or Next. A nonzero return arms the reply timeout.
    size_t request(uint64_t generation, uint64_t nowMs, uint8_t *out, size_t size) {
        if (state_ != State::Ready || !out || size < RequestBytes || !observe(generation, nowMs))
            return 0;
        const auto &p = properties[cursor_];
        put(out, Owner);
        put(out + 4, 1);
        put(out + 8, p.opcode);
        put(out + 12, 0);
        put(out + 16, p.id);
        put(out + 20, 0);
        sentMs_ = nowMs;
        state_ = State::Waiting;
        return RequestBytes;
    }

    Result receive(uint64_t generation, uint64_t nowMs, const uint8_t *data, size_t size) {
        if (generation != generation_ || state_ == State::Offline || !data ||
            (size != 16 && size != 24) || get(data) != Owner)
            return Result::Ignored;
        const uint32_t type = get(data + 4), opcode = get(data + 8), id = get(data + 12);
        // Houji change hints never consume a GET.
        if (size == 16 && type == 2 && opcode == 7 && (id == 0x30 || id == 0x32 || id == 0x80))
            return observe(generation, nowMs) ? Result::Notification : Result::Ignored;
        if (size != 24 || type != 1 || state_ != State::Waiting) return Result::Ignored;
        const auto &p = properties[cursor_];
        if (opcode != p.opcode || id != p.id || !observe(generation, nowMs)) return Result::Ignored;
        if (expired()) return onTimeout();

        const uint32_t raw = get(data + 16);
        // Interpret two's-complement readings without an out-of-range signed cast.
        const int32_t v = raw <= 0x7fffffff ? int32_t(raw) : -1 - int32_t(~raw);
        const uint32_t bit = 1u << cursor_;
        if (!get(data + 20) && v >= p.minimum && v <= p.maximum) {
            if (cursor_ == Capacity) pending_.sampledMs = nowMs;
            pending_.value[cursor_] = v;
            pending_.valid |= bit;
        } else if (bit & Required) {
            sample_ = {};
        }
        return advance();
    }

    Result timeout(uint64_t generation, uint64_t nowMs) {
        if (state_ != State::Waiting || !observe(generation, nowMs) || !expired()) return Result::Ignored;
        return onTimeout();
    }

    // Borrow until the next call. Only the first required reply dates a sample.
    const Sample *fresh(uint64_t generation, uint64_t nowMs) {
        if (!observe(generation, nowMs) || (sample_.valid & Required) != Required ||
            nowMs - sample_.sampledMs > FreshMs || (expired() && (Required & (1u << cursor_))))
            return nullptr;
        return &sample_;
    }

private:
    enum class State { Offline, Idle, Ready, Waiting };
    static constexpr uint32_t Owner = 0x800a;
    struct Property {
        uint32_t opcode, id;
        int32_t minimum, maximum;
    };
    // Only battery and USB GET. Keep raw units and current polarity. The
    // board's 12 V ceiling allows pack readings without assuming a 2S scale.
    static constexpr Property properties[Fields] = {
        {0x30,  4,         0,    10000}, // Capacity, 0.01 percent
        {0x30,  2,         0,        1}, // Present
        {0x30,  0,         1,        4}, // Status, UNKNOWN cannot establish power state
        {0x32,  0,         0,        1}, // USB online
        {0x30,  7,         1, 12000000}, // Voltage, uV
        {0x30, 12,     -4000,    12500}, // Temperature, 0.01 C
        {0x30,  9, -20000000, 20000000}, // Current, uA
        {0x30, 14,         0, 20000000}, // Charge counter, uAh
        {0x30, 17,         1, 20000000}, // Full, uAh
        {0x30, 16,         1, 20000000}, // Design, uAh
        {0x30, 15,         0,    10000}, // Cycles
    };

    static void put(uint8_t *p, uint32_t v) {
        for (unsigned i = 0; i < 4; ++i) p[i] = uint8_t(v >> (8 * i));
    }
    static uint32_t get(const uint8_t *p) {
        return uint32_t(p[0]) | uint32_t(p[1]) << 8 | uint32_t(p[2]) << 16 | uint32_t(p[3]) << 24;
    }

    // An earlier timestamp cannot revive an expired sample or request.
    bool observe(uint64_t generation, uint64_t nowMs) {
        if (generation != generation_ || state_ == State::Offline || nowMs < clockMs_) return false;
        clockMs_ = nowMs;
        return true;
    }

    bool expired() const {
        return state_ == State::Waiting && clockMs_ - sentMs_ >= TimeoutMs;
    }

    // GET replies carry no transaction ID. Never retry a timed-out field on
    // this connection. Losing a required field retires the entire generation.
    Result onTimeout() {
        const uint32_t bit = 1u << cursor_;
        if (bit & Required) {
            disconnect(generation_);
            return Result::Reconnect;
        }
        disabled_ |= bit;
        return advance();
    }

    Result advance() {
        do {
            ++cursor_;
        } while (cursor_ < Fields && (disabled_ & (1u << cursor_)));
        if (cursor_ == Fields) {
            sample_ = pending_;
            state_ = State::Idle;
            return Result::Done;
        }
        state_ = State::Ready;
        return Result::Next;
    }

    State state_ = State::Offline;
    unsigned cursor_ = 0;
    uint32_t disabled_ = 0;
    uint64_t generation_ = 0, clockMs_ = 0, sentMs_ = 0;
    Sample pending_ = {}, sample_ = {};
};
} // namespace nx769j_power
