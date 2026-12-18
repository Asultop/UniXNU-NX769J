// SPDX-License-Identifier: BSD-2-Clause-Patent
// The pineapple rproc driver passes 64 bytes to qmp_send on this board.
#pragma once
#include "AopLink.h"

namespace nx769j_power {
class AdspLoadState {
public:
    static constexpr uint32_t Bytes = 64, Box = AopLink::Local;
    static constexpr unsigned MaxPolls = 1024;
    enum Result : unsigned { Ack, WrongPhase, Busy, Lost, TimedOut, BadPayload };
    enum Phase : unsigned { Initial, Requested, Active, Releasing, Closed, Failed };
    Phase phase = Initial;
    unsigned polls = 0, kicks = 0;
    uint32_t pending = 0;

    // One worker owns the AP mailbox from the fresh channel ACK until release.
    // The first length write commits the request. Never clear it on timeout.
    template<class Bus>
    Result send(Bus &bus, bool on) {
        return sendImage(bus, on, false);
    }
    template<class Bus>
    Result sendModem(Bus &bus, bool on) {
        return sendImage(bus, on, true);
    }

private:
    template<class Bus>
    Result sendImage(Bus &bus, bool on, bool modem) {
        if (phase != (on ? Initial : Active)) return WrongPhase;
        phase = Failed;
        polls = 0;
        if (!bus.open()) return Busy;
        constexpr char enable[Bytes] = "{class: image, res: load_state, name: adsp, val: on}";
        constexpr char disable[Bytes] = "{class: image, res: load_state, name: adsp, val: off}";
        constexpr char start[Bytes] = "{class: image, res: load_state, name: modem, val: on}";
        constexpr char stop[Bytes] = "{class: image, res: load_state, name: modem, val: off}";
        const char *text = modem ? (on ? start : stop) : (on ? enable : disable);
        for (unsigned i = 0; i < Bytes; i += 4) {
            uint32_t word = 0;
            for (unsigned j = 0; j < 4; ++j) word |= uint32_t(uint8_t(text[i + j])) << (8 * j);
            bus.writeBox(Box + 4 + i, word);
            if (bus.read(Box + 4 + i) != word) return BadPayload;
        }
        if (!bus.open()) return Lost;
        phase = on ? Requested : Releasing;
        bus.writeBox(Box, Bytes);
        pending = bus.read(Box);
        if (pending != Bytes) return Lost;
        bus.messageKick();
        ++kicks;
        while (++polls <= MaxPolls) {
            Aoss d{};
            const auto state = d.inspect([&](unsigned off) { return bus.read(off); });
            pending = d.pending;
            if (state != Aoss::Changed) {
                if (pending && pending != Bytes) return Lost;
                d.pending = 0;
                if (d.up != 255 || !AopLink::idle(d)) return Lost;
                if (!pending) {
                    if (state != Aoss::Open) return Lost;
                    phase = on ? Active : Closed;
                    return Ack;
                }
            }
            if (polls == MaxPolls || !bus.wait(polls)) break;
        }
        return TimedOut;
    }
};
} // namespace nx769j_power
