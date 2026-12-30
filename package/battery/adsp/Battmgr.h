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
        Charge, Full, Design, Cycles,
        // Fields after Charge describe optional gauge and adapter details.
        ChargeType, BatteryMaxVoltage, Health, TimeToFull, TimeToEmpty,
        UsbVoltage, UsbCurrent, UsbVoltageMax, UsbCurrentMax,
        UsbInputCurrentLimit, UsbType, UsbAdapterType, UsbTemperature,
        UsbRealType, UsbTypeCCompliant, UsbSuspend, UsbPresent,
        TypeCOrientation, Fields
    };
    // Next permits one GET. Done closes the cycle. Check fresh() for a usable sample.
    enum class Result { Ignored, Next, Done, Reconnect, Notification };
    static constexpr size_t RequestBytes = 24;
    static constexpr size_t NotifyBytes = 28;
    static constexpr uint64_t TimeoutMs = 2000;
    static constexpr uint64_t FreshMs = 15000;
    // NX769J qti_battery_charger.c, battery_chg_notify_enable(). The
    // subscription has no property ID, gauge command or current limit.
    static void subscribe(uint8_t *out) {
        put(out, Owner);
        put(out + 4, 2);
        put(out + 8, 4);
        for (unsigned i = 12; i < NotifyBytes; i += 4) put(out + i, 0);
    }

    static bool subscriptionReply(const uint8_t *data, size_t size) {
        if (!data || (size != 12 && size != 16) || get(data) != Owner) return false;
        const auto type = get(data + 4);
        return (type == 1 || type == 2) && get(data + 8) == 4;
    }
    // The power-source ABI cannot distinguish missing V, T, I or charge
    // from a measured zero. Require the complete gauge group in one cycle.
    static constexpr uint32_t Required = (1u << Capacity) | (1u << Present) |
        (1u << Status) | (1u << UsbOnline) | (1u << Voltage) |
        (1u << Temperature) | (1u << Current) | (1u << Charge);

    // Numeric power_supply properties. Only capacity (%) and temperature
    // (0.1 C) change units. Keep voltage in uV and signed current in uA.
    // No healthd cache, fast-capacity override or inferred charge direction.
    struct Supply {
        uint32_t valid;
        int32_t value[Fields];
        bool has(Field field) const { return field < Fields && (valid & (1u << field)); }
    };

    // Two distinct charge-counter GET replies in the same channel.
    // Keep the measured sign and uAh resolution. USB input current and
    // rounded capacity are not substitutes for the pack counter.
    struct ChargeInterval {
        uint64_t fromMs, toMs;
        int32_t fromUa, toUa, deltaUah;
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

        // A single power-source view. The firmware owns charger control; this
        // only separates a fresh measurement from a retained or partial read.
        // Missing optional fields become zero and remain distinguishable
        // through valid, so the publisher never invents an adapter contract.
        struct Charger {
            uint32_t valid;
            bool external_known, external_connected;
            bool status_known, charging, fully_charged, suspended;
            int32_t status;
            int32_t effective_type;
            int32_t usb_type, adapter_type, real_type;
            int32_t battery_ma;
            int32_t input_mv, input_ma, input_max_mv, input_max_ma, input_limit_ma;
            int32_t input_temperature;
            int32_t typec_compliant, typec_orientation;
        };

        bool charger(uint64_t nowMs, Charger &out) const {
            Supply checked{};
            return charger(nowMs, out, checked);
        }

        bool charger(uint64_t nowMs, Charger &out, Supply &checked) const {
            out = {};
            if (!supply(nowMs, checked)) return false;
            const auto *v = checked.value;
            out.valid = checked.valid;
            out.status_known = true;
            out.status = v[Status];
            out.external_known = true;
            out.external_connected = v[UsbOnline] && (!checked.has(UsbPresent) || v[UsbPresent]);
            out.suspended = v[UsbSuspend] != 0;
            // NX769J PPS can report zero USB current while the battery takes
            // positive current. Check the pack direction before mA truncation.
            out.charging = v[Present] && out.external_connected && !out.suspended &&
                out.status == 1 && v[Current] > 0;
            out.fully_charged = v[Present] && out.status == 4;
            out.battery_ma = v[Current] / 1000;
            if (out.external_connected) {
                out.usb_type = v[UsbType];
                out.adapter_type = v[UsbAdapterType];
                out.real_type = v[UsbRealType];
                out.effective_type = out.real_type > 0 ? out.real_type :
                    (out.adapter_type > 0 ? out.adapter_type : out.usb_type);
                out.input_mv = v[UsbVoltage] / 1000;
                out.input_ma = v[UsbCurrent] / 1000;
                out.input_max_mv = v[UsbVoltageMax] / 1000;
                out.input_max_ma = v[UsbCurrentMax] / 1000;
                out.input_limit_ma = v[UsbInputCurrentLimit] / 1000;
                out.input_temperature = (v[UsbTemperature] + (v[UsbTemperature] > 0 ? 5 : -5)) / 10;
                out.typec_compliant = v[UsbTypeCCompliant];
                out.typec_orientation = v[TypeCOrientation];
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
        previous_ = current_ = {};
    }

    bool begin(uint64_t generation) {
        if (generation != generation_ || state_ != State::Idle) return false;
        pending_ = {};
        changed_ = false;
        counterMs_ = 0;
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
        if (size == 16 && type == 2 && opcode == 7 && (id == 0x30 || id == 0x32 || id == 0x80)) {
            if (!observe(generation, nowMs)) return Result::Ignored;
            // An unclassified supply change can straddle pack and USB
            // reads. Preserve the normal GET, but break interval continuity.
            previous_ = current_ = {};
            if (state_ != State::Idle) changed_ = true;
            return Result::Notification;
        }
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
            if (cursor_ == Charge) counterMs_ = nowMs;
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

    // Only skip optional fields which have not gone onto the wire. A GET
    // already sent must receive a reply or expire before its field is reused.
    Result finishOptional(uint64_t generation, uint64_t nowMs) {
        if (state_ != State::Ready || cursor_ <= Charge || !observe(generation, nowMs))
            return Result::Ignored;
        return complete();
    }

    // Borrow until the next call. Only the first required reply dates a sample.
    const Sample *fresh(uint64_t generation, uint64_t nowMs) {
        if (!observe(generation, nowMs) || (sample_.valid & Required) != Required ||
            nowMs - sample_.sampledMs > FreshMs || (expired() && (Required & (1u << cursor_))))
            return nullptr;
        return &sample_;
    }

    // A stale, repeated or contradictory pair supplies no direction.
    // This is separate from the firmware's instantaneous charging status.
    bool chargeInterval(uint64_t generation, uint64_t nowMs, ChargeInterval &out) {
        out = {};
        if (state_ != State::Idle || !fresh(generation, nowMs) || !previous_.ua || !current_.ua ||
            previous_.at >= current_.at || nowMs - previous_.start > FreshMs) return false;
        const int32_t delta = current_.uah - previous_.uah;
        if (!((delta > 0 && previous_.ua > 0 && current_.ua > 0) ||
              (delta < 0 && previous_.ua < 0 && current_.ua < 0))) return false;
        out = {previous_.at, current_.at, previous_.ua, current_.ua, delta};
        return true;
    }

private:
    enum class State { Offline, Idle, Ready, Waiting };
    static constexpr uint32_t Owner = 0x800a;
    struct Property {
        uint32_t opcode, id;
        int32_t minimum, maximum;
    };
    // Only battery and USB GET. Keep raw units and current polarity. The
    // board's 12 V battery ceiling and USB-PD 48 V port ceiling bound reads
    // without assuming a 2S scale or limiting the attached adapter.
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
        {0x30,  3,         0,    0xffff}, // Charge type
        {0x30,  8,         1, 12000000}, // Maximum battery voltage, uV
        {0x30,  1,         0,      0xff}, // Battery health code
        {0x30, 19,         0, 0x7fffffff}, // Time to full, seconds
        {0x30, 20,         0, 0x7fffffff}, // Time to empty, seconds
        {0x32,  1,         0, 48000000}, // USB voltage now, uV
        {0x32,  3, -20000000, 20000000}, // USB current now, uA
        {0x32,  2,         0, 48000000}, // USB maximum voltage, uV
        {0x32,  4,         0, 20000000}, // USB maximum current, uA
        {0x32,  5,         0, 20000000}, // USB input current limit, uA
        {0x32,  6,         0,    0xffff}, // USB type
        {0x32,  7,         0,    0xffff}, // USB adapter type
        {0x32, 10,     -4000,    12500}, // USB temperature, 0.01 C
        {0x32, 11,         0,      0x82}, // USB real type
        {0x32, 12,         0,         1}, // USB Type-C compliant
        {0x32, 14,         0,         1}, // USB input suspended
        {0x32, 15,         0,         1}, // USB present
        {0x30, 29,         0,    0xffff}, // Type-C CC orientation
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
        if (cursor_ == Fields) return complete();
        state_ = State::Ready;
        return Result::Next;
    }

    Result complete() {
        sample_ = pending_;
        state_ = State::Idle;
        previous_ = current_;
        current_ = {};
        Sample::Charger charger{};
        if (!changed_ && sample_.charger(clockMs_, charger) && sample_.value[Present]) {
            const int32_t ua = sample_.value[Current];
            if (charger.charging || (charger.status == 2 && ua < 0))
                current_ = {sample_.sampledMs, counterMs_, ua, sample_.value[Charge]};
        }
        return Result::Done;
    }

    State state_ = State::Offline;
    struct Counter { uint64_t start, at; int32_t ua, uah; };
    Counter previous_{}, current_{};
    uint64_t counterMs_ = 0;
    bool changed_ = false;
    unsigned cursor_ = 0;
    uint32_t disabled_ = 0;
    uint64_t generation_ = 0, clockMs_ = 0, sentMs_ = 0;
    Sample pending_ = {}, sample_ = {};
};
} // namespace nx769j_power
