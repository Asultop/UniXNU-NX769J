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
    enum class Action : unsigned { None, AdspOn, AdspOff, ModemOn, ModemOff };
    // A local receipt for one completed IPCC store. The wire has no token.
    struct Receipt {
        uint64_t generation = 0;
        Action action = Action::None;
    };
    struct Endpoint {
        const void *owner = nullptr;
        volatile uint32_t *ram = nullptr, *sender = nullptr;
        uint64_t generation = 0;
        bool valid() const {
            const auto a = reinterpret_cast<uintptr_t>(ram), b = reinterpret_cast<uintptr_t>(sender);
            return owner && generation && a && b && !((a | b) & 3u) &&
                   a <= UINTPTR_MAX-(Aoss::Size-1) && b <= UINTPTR_MAX-(AopLink::Send+3) &&
                   (a < b ? b - a >= Aoss::Size : a - b >= AopLink::Send + 4);
        }
        bool matches(const Endpoint &other) const {
            return owner == other.owner && ram == other.ram && sender == other.sender &&
                   generation == other.generation;
        }
    };
    // Reject nested calls before callbacks can publish or retire a request.
    struct Guard {
        unsigned &flag;
        const bool entered;
        explicit Guard(unsigned &busy) : flag(busy), entered(!__atomic_exchange_n(&busy,1u,__ATOMIC_ACQ_REL)) {}
        ~Guard() { if (entered) __atomic_store_n(&flag,0u,__ATOMIC_RELEASE); }
        Guard(const Guard &) = delete;
        Guard &operator=(const Guard &) = delete;
    };
    constexpr AdspLoadState() = default;
    AdspLoadState(const AdspLoadState &) = delete;
    AdspLoadState &operator=(const AdspLoadState &) = delete;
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
    unsigned busy = 0;
    Endpoint endpoint{};
    bool forModem = false;

    template<class Bus>
    Result sendImage(Bus &bus, bool on, bool modem) {
        Guard guard(busy);
        if (!guard.entered) return Busy;
        if (phase != (on ? Initial : Active) || (!on && modem != forModem)) return WrongPhase;
        phase = Failed;
        polls = 0;
        if (on) {
            endpoint = bus.mailbox();
            forModem = modem;
        }
        auto held = [&] { return endpoint.matches(bus.mailbox()); };
        if (!endpoint.valid() || !held()) return Lost;
        if (!bus.open()) return Busy;
        constexpr char enable[Bytes] = "{class: image, res: load_state, name: adsp, val: on}";
        constexpr char disable[Bytes] = "{class: image, res: load_state, name: adsp, val: off}";
        constexpr char start[Bytes] = "{class: image, res: load_state, name: modem, val: on}";
        constexpr char stop[Bytes] = "{class: image, res: load_state, name: modem, val: off}";
        const char *text = modem ? (on ? start : stop) : (on ? enable : disable);
        uint32_t staged[Bytes / 4]{};
        for (unsigned i = 0; i < Bytes; i += 4) {
            uint32_t word = 0;
            for (unsigned j = 0; j < 4; ++j) word |= uint32_t(uint8_t(text[i + j])) << (8 * j);
            if (!held() || !bus.open() || !held()) return Lost;
            staged[i / 4] = word;
            bus.writeBox(Box + 4 + i, word);
            if (!held()) return Lost;
            if (bus.read(Box + 4 + i) != word) return BadPayload;
        }
        // A writer could have changed an earlier word while the tail was
        // staged. Do not commit the length unless the full request agrees.
        for (unsigned i = 0; i < Bytes; i += 4) {
            if (!held()) return Lost;
            if (bus.read(Box + 4 + i) != staged[i / 4]) return BadPayload;
        }
        if (!held() || !bus.open() || !held()) return Lost;
        phase = on ? Requested : Releasing;
        bus.writeBox(Box, Bytes);
        if (!held()) return Lost;
        pending = bus.read(Box);
        if (pending != Bytes || !held()) return Lost;
        auto read = [&](unsigned off) { return held() ? bus.read(off) : UINT32_MAX; };
        Aoss before{};
        if (before.inspect(read) != Aoss::Busy || before.pending != Bytes || before.up != 255)
            return Lost;
        before.pending = 0;
        if (!AopLink::idle(before) || !held()) return Lost;
        const auto action = modem ? (on ? Action::ModemOn : Action::ModemOff) :
                                    (on ? Action::AdspOn : Action::AdspOff);
        const Receipt receipt = bus.messageKick({endpoint.generation,action});
        if (receipt.generation != endpoint.generation || receipt.action != action || !held()) return Lost;
        ++kicks;
        while (++polls <= MaxPolls) {
            Aoss d{};
            const auto state = d.inspect(read);
            if (!held()) return Lost;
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
