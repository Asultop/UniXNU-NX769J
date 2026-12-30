// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only AP owner, hardware mutex and MPSS peer. The endpoint and GLINK
// byte transport are the production implementations.
#include "../storage/Nx769jMpssEdge.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <initializer_list>

namespace {
using namespace nx_mpss;
constexpr unsigned Size = 0x200000, Toc = Size - 4096, Part = 0x50000, Bytes = 0x20000;
constexpr unsigned Ap = 1u << 16, Peer = 37u << 16;
uint32_t ram[Size / 4], before[Size / 4], ipcc[4096 / 4];
uint32_t &at(unsigned offset) { assert(offset < Size && !(offset & 3)); return ram[offset / 4]; }
struct Gate {
    bool grant, busy, held, releaseFail;
    unsigned locks, unlocks, checks, revoke;
} gate;
bool owns(void *context, uint64_t generation) {
    assert(context == &gate && generation == 42);
    return gate.grant;
}
bool acquire(void *context, uint64_t generation) {
    assert(owns(context, generation) && !gate.held);
    if (gate.busy) return false;
    ++gate.locks;
    return gate.held = true;
}
bool held(void *context, uint64_t generation) {
    assert(owns(context, generation) && gate.held);
    if (++gate.checks == gate.revoke) gate.grant = false;
    return gate.grant;
}
bool release(void *context, uint64_t generation) {
    assert(context == &gate && generation == 42 && gate.held);
    gate.held = false;
    ++gate.unlocks;
    return !gate.releaseFail;
}
const EdgeAccess access{&gate, 42, ram, ipcc, owns, acquire, held, release};

void reset() {
    assert(!gate.held && gate.locks == gate.unlocks);
    gate = {};
    gate.grant = true;
    memset(ipcc, 0, sizeof(ipcc));
    memset(ram, 0, sizeof(ram));
    at(Toc) = 0x434f5424;
    at(Toc + 4) = 1;
    at(Toc + 8) = 2;
    at(Toc + 32) = Part;
    at(Toc + 36) = Bytes;
    at(Toc + 44) = Ap;
    at(Toc + 48) = 64;
    at(Toc + 80) = 0x19f000;
    at(Toc + 84) = 0x60000;
    at(Toc + 92) = 2u << 16;
    at(Part) = 0x54525024;
    at(Part + 4) = Ap;
    at(Part + 8) = at(Part + 16) = Bytes;
    at(Part + 12) = 32;
    memset(&at(Part + 32), 0xed, Bytes - 32);
}

unsigned append(unsigned id, unsigned length) {
    unsigned address = Part + at(Part + 12), padded = (length + 7) & ~7u;
    assert(at(Part + 12) + padded + 16 <= at(Part + 16));
    memset(&at(address), 0, 16 + padded);
    at(address) = (id << 16) | 0xa5a5;
    at(address + 4) = padded;
    at(address + 8) = padded - length;
    at(Part + 12) += padded + 16;
    return address + 16;
}
unsigned remote(unsigned state) {
    unsigned p = append(435, 340);
    at(p) = 0x504d5324;
    at(p + 4) = 0x101;
    at(p + 8) = 1;
    at(p + 12) = 0x10010;
    memcpy(&at(p + 20), "slave-kernel", 13);
    at(p + 36) = state;
    return p;
}
void verifyCold(Edge &edge) {
    memcpy(before, ram, Size);
    assert(Edge::canPrepare(ram) && !memcmp(before, ram, Size) && !ipcc[3] && !gate.locks);
    assert(!edge.io().generation && edge.prepare(access) && edge.context() == &gate);
    assert(!edge.prepare(access) && edge.healthy() && gate.locks == 1 && gate.unlocks == 1);
    assert(ipcc[3] == 0x20002);
    for (unsigned i = 0; i < 1024; ++i) if (i != 3) assert(!ipcc[i]);
}
void integrated() {
    {
        reset();
        Edge stale;
        assert(!stale.stillCold());
        verifyCold(stale);
        // A cursor changed before the platform could reserve PAS.
        at(Part + 48 + 344 + 16 + 12) = 8;
        assert(!stale.stillCold() && !stale.healthy());
    }
    reset();
    Edge edge;
    verifyCold(edge);
    assert(edge.stillCold());
    const uint32_t master = Part + 48, desc = master + 344 + 16, tx = desc + 32 + 16;
    assert(at(master - 16) == ((428u << 16) | 0xa5a5) && at(master - 12) == 344 && at(master - 8) == 4);
    assert(at(master) == 0x504d5324 && at(master + 4) == 1 && at(master + 8) == Ap &&
           at(master + 12) == 0x10010 && !memcmp(&at(master + 20), "master-kernel", 14));
    assert(at(desc - 16) == ((478u << 16) | 0xa5a5) && at(desc - 12) == 32);
    assert(at(tx - 16) == ((479u << 16) | 0xa5a5) && at(tx - 12) == 16384);
    assert(Part + at(Part + 12) == tx + 16384);
    assert(!memcmp(before, ram, Part + 12));
    for (unsigned i = tx; i < tx + 16384; i += 4) assert(!at(i));
    assert(at(tx + 16384) == 0xedededed);
    auto io = edge.io();
    uint32_t word;
    assert(!io.owns(io.context, 43, nullptr));
    for (unsigned off : {0u, Part - 4, Part + Bytes, Size, 0xfffffffcu, Toc + 1})
        assert(!io.read32(io.context, off, &word));
    assert(!nx769j_mpss_link_start(&io));
    nx769j_mpss_status status{};
    assert(!nx769j_mpss_link_poll(0, &status) && !status.ready);
    unsigned slave = remote(6), rx = append(480, 16384);
    const uint32_t packet[] = {
        Ap, 1, Peer | 2, 7, 0x52435049, 0x5254, Ap | 4, 0,
        Peer | 5, 3, 52, 19, 64, 21, 64, 23,
        Peer | 9, 1, 52, 0, 1, 4, 0, 0xfffffffeu, 0, 20, 1, 0xfffffffeu,
        4, 2, 1, 0, 0x22, 0
    };
    memcpy(&at(rx), packet, sizeof(packet));
    at(desc + 12) = sizeof(packet);
    memcpy(before, ram, Size);
    assert(!nx769j_mpss_link_poll(1, &status));
    assert(status.ready && status.handover && status.channel && status.dms && status.pd_mapper &&
           status.transmitted == 3);
    assert(at(tx) == Ap && at(tx + 4) == 1 && !at(desc) && at(desc + 4) &&
           at(desc + 8) == sizeof(packet) && at(desc + 12) == sizeof(packet) && ipcc[3] == 0x20000);
    for (unsigned i = 0; i < Size; i += 4)
        if (i != desc + 4 && i != desc + 8 && !(i >= tx && i < tx + at(desc + 4)))
            assert(at(i) == before[i / 4]);
    nx769j_mpss_link_stop();
    assert(!edge.stopAcknowledged() && !edge.clearStop());
    assert(edge.requestStop() && at(master + 36) == 1 && ipcc[3] == 0x20002);
    assert(!edge.requestStop() && !edge.stopAcknowledged() && !edge.clearStop());
    at(slave + 36) = 8;
    ipcc[3] = 0;
    assert(edge.stopAcknowledged() && edge.clearStop() && !at(master + 36) && ipcc[3] == 0x20002);
    assert(!edge.clearStop() && edge.healthy());
}

void inherited() {
    reset();
    at(Toc + 44) = at(Part + 4) = 1;
    auto desc = append(478, 32), tx = append(479, 16384);
    auto slave = remote(0), rx = append(480, 4096);
    at(tx) = 0x11223344;
    Edge edge;
    verifyCold(edge);
    assert(at(tx) == 0x11223344);
    nx769j_mpss_rings rings{desc, tx, 16384, rx, 4096};
    auto io = edge.io();
    assert(io.owns(io.context, 42, &rings));
    rings.rx += 4;
    assert(!io.owns(io.context, 42, &rings));
    at(slave + 36) = 2;
    assert(io.write32(io.context, tx, 0xabababab) && io.write32(io.context, tx + 4, 0xcdcdcdcd));
    assert(io.write32(io.context, desc + 4, 8) && !io.kick(io.context, 3, 0) &&
           !io.kick(io.context, 2, 2) && io.kick(io.context, 2, 0));
    assert(!io.kick(io.context, 2, 0));
    at(slave + 36) = 10;
    assert(!edge.requestStop() && !edge.stopAcknowledged());
}

void brokenStop(unsigned test) {
    reset();
    Edge edge;
    verifyCold(edge);
    constexpr unsigned request=Part+48+36;
    const unsigned s=remote(2);
    assert(edge.requestStop() && at(request)==1);
    // A healthy peer may need multiple polls before raising StopAck.
    assert(!edge.stopAcknowledged() && edge.healthy());
    at(s+36)=8;
    if (test==5) assert(edge.stopAcknowledged());
    switch (test) {
    case 0: at(s+36)=9; break;
    case 1: at(s+36)=128; break;
    case 2: at(s+16)=1; break;
    case 3: at(s)^=1; break;
    case 4: gate.grant=false; break;
    case 5: at(s+36)=0; break;
    case 6: at(request)=0; break;
    default: assert(false);
    }
    ipcc[3]=0;
    assert(!edge.stopAcknowledged());
    gate.grant=true;
    at(s+16)=0;
    at(s)=0x504d5324;
    at(s+36)=8;
    at(request)=1;
    assert(!edge.stopAcknowledged() && !edge.clearStop());
    assert(!edge.healthy() && !ipcc[3] && at(request)==1 && !gate.held);
}

void invalid(unsigned test) {
    reset();
    switch (test) {
    case 0: at(Toc) ^= 1; break;
    case 1: at(Toc + 4) = 2; break;
    case 2: at(Toc + 8) = 85; break;
    case 3: at(Toc + 80) = Part + 4096; break;
    case 4: at(Toc + 92) = 1; break;
    case 5: at(Toc + 36) = 0xffffffff; break;
    case 6: at(Part + 4) = 2; break;
    case 7: at(Part + 12) = Bytes + 8; break;
    case 8: at(Part + 16) = 0x4000; break;
    case 9: at(Toc + 48) = 41; break;
    case 10: append(478, 32); append(478, 32); break;
    case 11: append(479, 4096); break;
    case 12: append(428, 340); break;
    case 13: append(480, 24); break;
    case 14: remote(2); break;
    case 15: at(remote(0) + 16) = 1; break;
    case 16: at(append(478, 32) + 8) = 8; break;
    case 17: append(999, 40); at(Part + 36) = 0xfffffff8; break;
    case 18: at(Part + 16) = Bytes - 128;
             at(Part + Bytes - 64) = (480u << 16) | 0xa5a5;
             at(Part + Bytes - 60) = 64;
             at(Part + Bytes - 56) = 0; break;
    case 19: append(900, 16); at(Part + 40) = 0xffff0000; break;
    case 20: remote(0); remote(0); break;
    default: assert(false);
    }
    Edge edge;
    memcpy(before, ram, Size);
    assert(!Edge::canPrepare(ram) && !edge.prepare(access) && !edge.io().generation);
    assert(!memcmp(before, ram, Size) && !ipcc[3]);
}

void denied(unsigned test) {
    reset();
    Edge edge;
    switch (test) {
    case 0: gate.grant = false; break;
    case 1: gate.busy = true; break;
    case 2: gate.revoke = 1; break;
    case 3: gate.revoke = 100; break;
    case 4: gate.releaseFail = true; break;
    default: assert(false);
    }
    assert(!edge.prepare(access) && !edge.healthy() && !edge.io().generation);
    if (test != 4) assert(!ipcc[3] && at(Part + 12) == 32);
}

void blockedWrite(unsigned test) {
    reset();
    Edge edge;
    verifyCold(edge);
    auto io = edge.io();
    const unsigned desc = Part + 408, tx = desc + 48;
    const unsigned slave = remote(2), rx = append(480, 4096);
    unsigned address = tx;
    switch (test) {
    case 0: address = desc; break;
    case 1: address = desc + 12; break;
    case 2: address = desc + 4; break;
    case 3: address = desc + 8; break;
    case 4: address = rx; break;
    case 5: address = tx + 12; break;
    case 6: address = slave + 36; break;
    case 7: at(slave + 36) = 3; break;
    case 8: at(slave + 16) = 1; break;
    case 9: gate.busy = true; break;
    case 10: gate.revoke = gate.checks + 2; break;
    case 11: at(Toc + 80) = Part; break;
    case 12: append(479, 16384); break;
    case 13: at(desc) = 8; break; // No room after the GLINK reserve.
    case 14: at(Part + 12) = 32; break;
    default: assert(false);
    }
    memcpy(before, ram, Size);
    ipcc[3] = 0;
    assert(!io.write32(io.context, address, 8));
    assert(!memcmp(before, ram, Size) && !ipcc[3]);
}
} // namespace

int main() {
    integrated();
    inherited();
    for (unsigned i = 0; i < 21; ++i) invalid(i);
    for (unsigned i = 0; i < 5; ++i) denied(i);
    for (unsigned i = 0; i < 15; ++i) blockedWrite(i);
    for (unsigned i = 0; i < 7; ++i) brokenStop(i);
    assert(!gate.held && gate.locks == gate.unlocks);
    puts("PASS: MPSS edge 50 cases, cold GLINK to DMS, stop and grant checks");
}
