// SPDX-License-Identifier: BSD-2-Clause-Patent
// PM8550 and PM8550B, digital major 4. See docs/official-bcl.md.
#pragma once
#include <stdint.h>

namespace nx769j_bcl {
enum State { Waiting, Error, Unsupported, Disabled, NoAdc, NoSample, Valid, Alarm };
inline const char *name(State s) {
    constexpr const char *names[] = {"waiting", "error", "unsupported", "disabled",
                                     "no-adc", "no-sample", "valid", "alarm"};
    return names[s];
}

enum class Current : unsigned { Skipped, Timeout, Error, Zero, Rejected, Valid };
inline const char *name(Current state) {
    constexpr const char *names[] = {"skipped", "timeout", "error", "zero", "rejected", "valid"};
    return names[unsigned(state)];
}

// bcl_pmic5.ko, PM8550B major 4, no QG or CCM override. The vendor
// thermal interface substitutes last_val on different codes per channel.
// A substituted value is never a new sample for the XNU guard.
struct Adc {
    int value;
    bool cached;
};
inline Adc ibat(uint8_t raw, int last) {
    const int code = raw < 128 ? int(raw) : int(raw) - 256;
    return raw ? Adc{code * 93753 / 1000, false} : Adc{last, true};
}
inline Adc vbat(uint8_t raw, int last) {
    return raw == 0x7f ? Adc{last, true} : Adc{int(raw) * 49827 / 1000, false};
}

// One owner, the 50 ms EPSS worker. Cache only immutable identification.
struct Bank {
    State state;
    unsigned skip, faults, mv;
    uint8_t major, param, enable, irq, raw, tripped;
    bool identified;

    template<class Read> void poll(unsigned sid, Read read) {
        if (skip) { --skip; return; }
        mv = raw = irq = enable = 0;
        auto get = [&](unsigned offset, uint8_t &v) {
            if (read(sid, offset, &v) && v != 0xff) return true;
            ++faults;
            state = Error;
            skip = 19; // Retry that bank in one second. Never stall the other bank.
            return false;
        };
        if (!identified) {
            if (!get(0x01, major) || !get(0x0e, param)) return;
            identified = true;
        }
        if (major != 4) { state = Unsupported; return; }
        if (!get(0x46, enable)) return;
        if (!(enable & 0x80)) { state = Disabled; skip = 19; return; }
        // Comparator levels are meaningful even without a voltage ADC.
        if (!get(0x08, irq)) return;
        if (irq & 7) {
            tripped |= irq & 7;
            state = Alarm;
            return;
        }
        if (!(param & 1)) { state = NoAdc; return; }
        if (!get(0x76, raw)) return;
        const auto voltage = vbat(raw, 0);
        if (voltage.cached || !raw || raw > 0x7f) { state = NoSample; return; }
        mv = unsigned(voltage.value);
        state = Valid;
    }
};

// These bands are board policy for the quantized SID7 channel. A zero
// ceiling selects the first validated XO row. Domain 0 remains read-only.
enum Band : unsigned { Minimum, Third, Half, Normal };
struct Guard {
    Bank banks[2];
    unsigned good, low, lowMv;
    bool enabled;
    Band band;
    unsigned aboveFloor, aboveThird;
    // Five-second report window. Capture dips between printed samples.
    unsigned samples, invalid, minimumMv, floorTicks;

    // Only the diagnostic mirror keeps Android last_val. An uninitialized
    // cache and a successful zero read are both unavailable to XNU.
    int lastAndroidMa;
    bool haveAndroidMa;
    template<class Read> Current current(Read read, uint8_t &raw, int &ma) {
        const Bank &b = banks[1];
        raw = 0;
        ma = 0;
        if (!enabled || b.state != Valid || b.major != 4 || b.param != 0x47) return Current::Skipped;
        uint8_t value = 0;
        const auto status = read(&value);
        if (status != Current::Valid) return status;
        raw = value;
        const auto current = ibat(raw, lastAndroidMa);
        if (current.cached) return Current::Zero;
        lastAndroidMa = current.value;
        haveAndroidMa = true;
        if (raw == 0xff) return Current::Rejected;
        ma = current.value;
        return Current::Valid;
    }

    void gap() {
        good = low = aboveFloor = aboveThird = 0;
        band = Minimum;
    }
    void resetWindow() { samples = invalid = minimumMv = floorTicks = 0; }

    bool tripped() const { return lowMv || banks[0].tripped || banks[1].tripped; }
    bool ready() const { return enabled && !tripped() && good == 8; }
    unsigned cap(unsigned highest) const {
        if (!enabled) return highest;
        if (tripped() || low || band == Minimum) return 0;
        if (band == Third) return highest / 3;
        return ready() ? highest : highest / 2;
    }
    template<class Read> void poll(Read read) {
        if (!enabled) return;
        banks[0].poll(1, read);
        banks[1].poll(7, read);
        // RAM27: SID1 is comparator-only. SID7 has a voltage channel. Do
        // not infer pack voltage, charge state or a hardware trip threshold.
        const Bank &a = banks[0], &b = banks[1];
        const bool valid = b.state == Valid && b.param == 0x47;
        if (valid && b.mv <= 3300) {
            if (low < 4) ++low;
            if (low == 4 && !lowMv) lowMv = b.mv;
        } else low = 0;
        ++samples;
        if (valid && (!minimumMv || b.mv < minimumMv)) minimumMv = b.mv;
        const bool complete = a.state == NoAdc && a.param == 0x30 && valid;
        if (!complete) ++invalid;
        if (!complete || tripped()) {
            good = aboveFloor = aboveThird = 0;
            band = Minimum;
        } else {
            // Downgrade in this tick. Require a full window above each
            // recovery threshold. One ADC code is about 50 mV.
            auto streak = [&](unsigned &count, unsigned threshold) {
                if (b.mv <= threshold) count = 0;
                else if (count < 8) ++count;
            };
            streak(aboveFloor, 3450);
            streak(aboveThird, 3550);
            streak(good, 3600);
            if (b.mv <= 3400) band = Minimum;
            else if (b.mv <= 3500 && band > Third) band = Third;
            else if (b.mv <= 3600 && band > Half) band = Half;
            if (good == 8) band = Normal;
            else if (aboveThird == 8) band = Half;
            else if (aboveFloor == 8 && band < Third) band = Third;
        }
        if (band == Minimum) ++floorTicks;
    }
};
} // namespace nx769j_bcl
