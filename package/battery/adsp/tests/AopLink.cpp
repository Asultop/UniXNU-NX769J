// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../AopLink.h"
#include <cassert>
#include <initializer_list>
using namespace nx769j_power;

struct Bus {
    uint32_t ram[256] = {0x4d41494c, 1, 0, 65535, 65535, 65535, 65535,
                         104, 192, 65535, 65535, AopLink::Down, AopLink::Down, 728, 296};
    unsigned maps = 0, writes = 0, kicks = 0, confirmAfter = 4;
    bool rejectMap = false, lateMessage = false, loseLink = false, ignoreWrite = false;
    uint32_t read(unsigned off) {
        assert(!(off & 3) && (off < 60 || off == 192 || off == 296));
        return ram[off / 4];
    }
    Aoss snapshot() {
        Aoss d = {};
        d.inspect([this](unsigned off) { return read(off); });
        return d;
    }
    bool mapSender() {
        ++maps;
        if (lateMessage) ram[74] = 100;
        return !rejectMap;
    }
    void openChannel() {
        assert(maps == 1 && !writes && !ram[74]);
        ++writes;
        if (!ignoreWrite) ram[11] = Aoss::Up;
    }
    void kick() {
        ++kicks;
        assert(writes == 1 && kicks == 1 && ram[11] == Aoss::Up);
        if (loseLink) ram[3] = AopLink::Down;
    }
    bool wait(unsigned n) {
        if (confirmAfter == n) ram[12] = Aoss::Up;
        return true;
    }
};

int main() {
    AopLink link = {};
    for (uint32_t initial : {0u, AopLink::Down}) {
        Bus bus;
        bus.ram[11] = bus.ram[12] = initial;
        assert(link.connect(bus, bus.snapshot()) == AopLink::Confirmed && link.polls == 5);
        assert(link.connect(bus, bus.snapshot()) == AopLink::Inherited && bus.kicks == 1);
    }
    for (unsigned i : {0u, 1u, 2u, 3u, 4u, 5u, 6u, 7u, 8u, 9u, 10u, 11u, 12u, 13u, 14u, 48u, 74u}) {
        Bus bus;
        bus.ram[i] ^= 4;
        assert(link.connect(bus, bus.snapshot()) == AopLink::Rejected && !bus.writes);
    }
    Bus changed, late, unmapped, stuck, lost, dropped;
    Bus incoming;
    unsigned reads = 0;
    Aoss sample = {};
    assert(sample.inspect([&](unsigned off) {
        if (off == 192 && ++reads == 2) incoming.ram[48] = 64;
        return incoming.read(off);
    }) == Aoss::Changed);
    incoming.ram[11] = incoming.ram[12] = Aoss::Up;
    assert(incoming.snapshot().peerPending == 64);
    assert(link.connect(incoming, incoming.snapshot()) == AopLink::Rejected && !incoming.maps);
    Aoss previous = changed.snapshot();
    changed.ram[2] ^= 1;
    assert(link.connect(changed, previous) == AopLink::Rejected && !changed.maps);
    late.lateMessage = true;
    assert(link.connect(late, previous) == AopLink::Rejected && !late.writes);
    unmapped.rejectMap = true;
    assert(link.connect(unmapped, previous) == AopLink::Unmapped && !unmapped.writes);
    stuck.confirmAfter = 0;
    assert(link.connect(stuck, previous) == AopLink::TimedOut && link.polls == AopLink::MaxPolls);
    assert(stuck.writes == 1 && stuck.kicks == 1 && stuck.ram[11] == Aoss::Up);
    lost.loseLink = true;
    assert(link.connect(lost, previous) == AopLink::Lost && lost.kicks == 1);
    dropped.ignoreWrite = true;
    assert(link.connect(dropped, previous) == AopLink::Lost && !dropped.kicks);
}
