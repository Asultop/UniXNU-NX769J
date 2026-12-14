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
        if (!raw || raw >= 0x7f) { state = NoSample; return; }
        mv = unsigned(raw) * 49827u / 1000;
        state = Valid;
    }
};

struct Guard {
    Bank banks[2];
    unsigned good;
    bool enabled;

    bool tripped() const { return banks[0].tripped || banks[1].tripped; }
    bool ready() const { return !enabled || (!tripped() && good == 8); }
    unsigned cap(unsigned highest) const {
        if (tripped()) return 0;
        return ready() ? highest : highest / 2;
    }
    template<class Read> void poll(Read read) {
        if (!enabled) return;
        banks[0].poll(1, read);
        banks[1].poll(7, read);
        // This is a conservative test policy, not a pack voltage or PMIC trip.
        for (const auto &bank : banks) {
            if (bank.state != Valid || bank.mv <= 3600) { good = 0; return; }
        }
        if (good < 8) ++good;
    }
};
} // namespace nx769j_bcl
