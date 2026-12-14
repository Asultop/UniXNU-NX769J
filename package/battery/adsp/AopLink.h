// SPDX-License-Identifier: BSD-2-Clause-Patent
// Resume the established AOSS link handed to NX769J. See docs/official-aop-link.md.
#pragma once
#include "ProxyPower.h"

namespace nx769j_power {
struct AopLink {
    // Both AOP images place a 104-byte AOP box after the 192-byte prefix.
    static constexpr uint32_t Peer = 0xc0, PeerBytes = 104, Local = Peer + PeerBytes;
    static constexpr uint32_t Channel = 0x2c, Down = 0xffff0000;
    static constexpr uint32_t Ipcc = 0x406000, Send = 0x0c, AopQmp = 0;
    static constexpr unsigned MaxPolls = 128;
    enum Result : unsigned { Confirmed, Inherited, Rejected, Lost, TimedOut, Unmapped };
    Aoss first, last;
    unsigned polls, kicks;

    static bool idle(const Aoss &d) {
        return d.magic == 0x4d41494c && d.version == 1 && !d.features &&
               d.peerOffset == Peer && d.peerSize == PeerBytes && !d.peerPending &&
               d.offset == Local && d.size == Aoss::Size - Local && !d.pending && (d.up & 0x3f) == 0x3f;
    }

    // Scope: the device's one post-UEFI AOP client. The AOP already has
    // both link directions and its own channel acknowledged. Bring up only
    // the AP channel. Leave an inherited request or message untouched.
    template<class Bus>
    Result connect(Bus &bus, const Aoss &previous) {
        *this = {};
        auto read = [&](unsigned off) { return bus.read(off); };
        auto status = first.inspect(read);
        last = first;
        if (!idle(previous) || !idle(first) || first.channel != previous.channel || first.ack != previous.ack)
            return Rejected;
        if (status == Aoss::Open) return Inherited;
        if (status != Aoss::Closed || first.up != 0x3f || first.channel != first.ack ||
            (first.channel && first.channel != Down)) return Rejected;
        if (!bus.mapSender()) return Unmapped;
        // Mapping can sleep. Recheck both owners and mailbox occupancy.
        if (last.inspect(read) != Aoss::Closed || !idle(last) ||
            last.channel != first.channel || last.ack != first.ack) return Rejected;
        bus.openChannel();
        if (read(Channel) != Aoss::Up) return Lost;
        bus.kick();
        ++kicks;
        while (polls < MaxPolls) {
            ++polls;
            status = last.inspect(read);
            if (status != Aoss::Changed) {
                if (!idle(last) || last.channel != Aoss::Up) return Lost;
                if (status == Aoss::Open) return Confirmed;
                if (status != Aoss::Closed || last.ack != first.ack) return Lost;
            }
            if (polls == MaxPolls || !bus.wait(polls)) break;
        }
        // Timeout does not confer ownership of a late ACK. Never reset the
        // bootloader's underlying link or retry the write in this boot.
        return TimedOut;
    }
};
} // namespace nx769j_power
