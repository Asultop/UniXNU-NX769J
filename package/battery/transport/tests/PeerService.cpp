// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise the worker interface in ordinary RAM. No XNU or firmware inputs.
#include "../PeerService.h"
#include "Smp2pEdge.h"
#include <initializer_list>

using namespace nx769j_power;
using Result = PeerService::Result;
static uint32_t before[SmemSize / 4];
static constexpr struct { uint8_t op, id; int32_t value; } readings[] = {
    {0x30, 4, 6825}, {0x30, 2, 1}, {0x30, 0, 2}, {0x32, 0, 1},
    {0x30, 7, 8075000}, {0x30, 12, -125}, {0x30, 9, -644000},
    {0x30, 14, 31000}, {0x30, 17, 4400000}, {0x30, 16, 4500000},
    {0x30, 15, 99}, {0x30, 3, 2}, {0x30, 8, 9000000}, {0x30, 1, 1},
    {0x30, 19, 7200}, {0x30, 20, 0}, {0x32, 1, 9000000}, {0x32, 3, 1500000},
    {0x32, 2, 9000000}, {0x32, 4, 3000000}, {0x32, 5, 2000000},
    {0x32, 6, 6}, {0x32, 7, 6}, {0x32, 10, 3100}, {0x32, 11, 8},
    {0x32, 12, 1}, {0x32, 14, 0}, {0x32, 15, 1}, {0x30, 29, 1},
};
static_assert(sizeof(readings) / sizeof(*readings) == Battmgr::Fields);
static constexpr uint32_t AllValid = (uint32_t(1) << Battmgr::Fields) - 1;

struct Board : Smp2pEdge {
    static constexpr uint32_t AP = 1u << 16, DSP = 7u << 16;
    PeerService service;
    PeerService::Stamp now{37, 100};
    Battmgr::Sample sample{};
    Battmgr::Supply supply{};
    bool revokeOnBell = false;

    static bool notify(void *ctx, uint32_t client, uint32_t signal) {
        auto &m = *static_cast<Board *>(static_cast<MappedEdge *>(ctx));
        const bool sent = MappedEdge::ring(ctx, client, signal);
        if (m.revokeOnBell) m.revokeAt = m.checks + 1;
        return sent;
    }

    Board() {
        Smp2pEndpoint endpoint;
        assert(endpoint.prepare(now.generation, smpOwner()) == Smp2pEndpoint::Result::Ok);
        endpoint.disconnect(now.generation);
        assert(bells == 1 && !ap[9]);
    }

    Result tick(unsigned ms = 1) {
        now.ms += ms;
        sample.valid = ~0u;
        supply.valid = ~0u;
        const auto result = service.poll(now, sample, supply);
        assert(result == Result::Sample || !supply.valid);
        assert(result == Result::Sample || (!sample.valid && !sample.sampledMs));
        return result;
    }

    void stopped(Result expected) {
        assert(!service.active() && service.result() == expected);
        const unsigned calls = checks, signals = kicks;
        std::memcpy(before, mem, sizeof(mem));
        assert(tick() == Result::Stale && !service.begin(now, owner()));
        assert(checks == calls && kicks == signals && bells == 1 && !std::memcmp(before, mem, sizeof(mem)));
    }

    void unchanged(Result expected, unsigned ms = 1) {
        const unsigned signals = kicks;
        std::memcpy(before, mem, sizeof(mem));
        assert(tick(ms) == expected && kicks == signals && !std::memcmp(before, mem, sizeof(mem)));
        if (expected != Result::Waiting) stopped(expected);
    }

    void push(std::initializer_list<uint32_t> words) {
        for (auto word : words) {
            rx[d[3] / 4] = word;
            d[3] = (d[3] + 4) % RxSize;
            assert(d[3] != d[2]);
        }
    }

    void start() {
        addPeer();
        addRx();
        assert(service.begin(now, owner()) && !kicks);
        in[9] = Smp2p::Ready;
        assert(tick() == Result::Waiting && kicks == 1 && d[1] == 8);
    }

    void channel() {
        assert(tx[0] == (AP | glink::Version) && tx[1] == glink::Reuse);
        push({AP | glink::VersionAck, glink::Reuse, DSP | glink::Open, 19, 0, 0, 0, 0, 0, 0});
        std::memcpy(rx + 4, "PMIC_RTR_ADSP_APPS", 19);
        push({AP | glink::OpenAck, 0, DSP | glink::Intent, 1, 256, 73});
        assert(tick() == Result::Waiting && service.report().up && d[1] == 160 && d[2] == d[3]);
        assert(tx[2] == (DSP | glink::OpenAck) && tx[4] == (AP | glink::Open) && tx[12] == (AP | glink::Intent));
    }
};

static void cycle(Battmgr::Field failed = Battmgr::Fields, bool revoke = false) {
    Board m;
    auto &s = m.service;
    auto owner = m.owner();
    owner.doorbell = Board::notify;
    assert(s.begin(m.now, owner) && s.report().items == 0xe);
    m.unchanged(Result::Waiting);
    m.addPeer();
    m.in[1] = 0; // 443 allocated, version unpublished.
    m.unchanged(Result::Waiting);
    m.in[1] = 0x101;
    m.in[3] = 16; // Header published, no named slot yet.
    m.unchanged(Result::Waiting);
    m.in[3] = 0x10010;
    m.unchanged(Result::Waiting);
    assert(s.report().items == 0xf && s.report().peer.hasSlave && !s.report().peer.ready);
    m.in[9] = Smp2p::Ready | Smp2p::Handover;
    m.unchanged(Result::Waiting);
    assert(s.report().peer.ready && !s.report().fifo);
    m.addRx();
    assert(m.tick() == Result::Waiting && s.report().items == 0x1f && s.report().fifo && m.kicks == 1);
    m.channel();

    const auto capacityMs = m.now.ms + 1;
    const bool required = Battmgr::Required & (1u << failed);
    const auto end = revoke ? Result::LinkLost : required ? Result::InvalidSample : Result::Sample;
    for (unsigned i = 0; i < Battmgr::Fields; ++i) {
        const uint32_t op = readings[i].op;
        const uint32_t get[] = {m.AP | glink::Data, 73, 24, 0, 0x800a, 1, op, 0,
                                readings[i].id, 0};
        const auto head = m.d[1];
        assert(!std::memcmp(m.tx + (head - sizeof(get)) / 4, get, sizeof(get)));
        m.d[0] = head;
        m.push({m.DSP | glink::DoneReuse, 73, m.DSP | glink::Data, 1, 24, 0,
                0x800a, 1, op, readings[i].id, uint32_t(readings[i].value),
                unsigned(i == failed)});
        const bool last = i + 1 == Battmgr::Fields;
        m.revokeOnBell = last && revoke; // Loss after the last RX ACK, before fresh().
        assert(m.tick() == (last ? end : Result::Waiting));
        assert(m.d[0] == head && m.d[1] == head + 8 + (last ? 0 : 40) && m.d[2] == m.d[3]);
        assert(m.tx[head / 4] == (m.AP | glink::DoneReuse) && m.tx[head / 4 + 1] == 1);
    }
    assert(!m.ap[9] && !m.ap[4] && m.bells == 1);
    if (end != Result::Sample) return m.stopped(end);
    assert(m.sample.sampledMs == capacityMs && m.sample.valid == (AllValid & ~(1u << failed)));
    for (unsigned i = 0; i < Battmgr::Fields; ++i)
        if (i != failed) assert(m.sample.value[i] == readings[i].value);
    assert(m.supply.valid == m.sample.valid);
    assert(m.supply.value[Battmgr::Capacity] == 68 && m.supply.value[Battmgr::Temperature] == -13);
    assert(m.supply.value[Battmgr::Current] == -644000);
    assert(m.supply.value[Battmgr::Voltage] == (failed == Battmgr::Voltage ? 0 : 8075000));
    m.stopped(Result::Sample);
}

static void ownership() {
    for (unsigned mode = 0; mode < 5; ++mode) {
        Board m;
        auto o = m.owner();
        switch (mode) {
        case 0: o.owns = nullptr; break;
        case 1: o.doorbell = nullptr; break;
        case 2: o.bytes -= 4; break;
        case 3: o.smem = nullptr; break;
        case 4: m.revokeAt = 1; break;
        }
        std::memcpy(before, m.mem, sizeof(before));
        assert(!m.service.begin({0, 0}, o) && !m.checks);
        assert(!m.service.begin(m.now, o) && !m.service.report().items && !m.kicks);
        assert(!std::memcmp(before, m.mem, sizeof(before)));
        m.stopped(Result::Denied);
    }
    for (unsigned check = 1; check <= 3; ++check) {
        Board m;
        m.addPeer();
        m.addRx();
        assert(m.service.begin(m.now, m.owner()));
        m.in[9] = Smp2p::Ready;
        m.revokeAt = m.checks + check; // Before survey, service or publication.
        m.unchanged(check == 1 ? Result::Denied : Result::LinkLost);
    }
    Board m;
    assert(m.service.begin(m.now, m.owner()));
    const auto calls = m.checks;
    assert(!m.service.begin({38, 0}, m.owner()));
    m.service.disconnect(36);
    assert(m.service.poll({36, 9999}, m.sample) == Result::Stale && m.service.active() && m.checks == calls);
    m.service.disconnect(37);
    m.stopped(Result::Cancelled);
    ++m.now.generation;
    m.start();
}

static void hazards() {
    for (unsigned mode = 0; mode < 6; ++mode) {
        Board m;
        m.addPeer();
        m.addRx();
        switch (mode) {
        case 0: m.in[9] = Smp2p::Ready; break;
        case 1: m.in[9] = Smp2p::Handover; break;
        case 2: m.d[3] = 8; break;
        case 3: m.d[0] = m.d[1] = 8; break;
        case 4: m.part[3] = m.Free; break; // No AP endpoint.
        case 5: m.toc[2] = 2; std::memcpy(m.toc + 20, m.toc + 8, 48); break;
        }
        std::memcpy(before, m.mem, sizeof(before));
        assert(!m.service.begin(m.now, m.owner()) && !m.kicks && !std::memcmp(before, m.mem, sizeof(before)));
        m.stopped(Result::Unsafe);
    }
    for (unsigned mode = 0; mode < 7; ++mode) {
        Board m;
        m.start();
        m.channel();
        m.push({glink::ReadNotif, 0});
        switch (mode) {
        case 0: m.in[9] |= Smp2p::Fatal; break;
        case 1: m.in[9] |= Smp2p::StopAck; break;
        case 2: m.in[9] = 0; break;
        case 3: m.in[4] = Smp2p::RestartDone; break;
        case 4: m.in[1] = 1; break;
        case 5: m.in[3] = 16; break;
        case 6: m.part[3] -= 16 + m.RxSize; break;
        }
        m.unchanged(mode ? Result::Restart : Result::Fatal);
    }
    Board late;
    assert(late.service.begin(late.now, late.owner()));
    late.addPeer();
    late.in[9] = Smp2p::Ready; // Missing 443 was never a low baseline.
    late.unchanged(Result::Unsafe);
    Board handover;
    handover.addPeer();
    assert(handover.service.begin(handover.now, handover.owner()));
    handover.in[9] = Smp2p::Handover;
    handover.unchanged(Result::Waiting);
    assert(!handover.service.report().peer.ready);
    handover.in[9] |= Smp2p::Ready;
    handover.unchanged(Result::Waiting);
    assert(handover.service.report().peer.ready && !handover.service.report().fifo);
    handover.in[4] = Smp2p::RestartDone;
    handover.addRx(); // Restart and late RX arrive in the same observation.
    handover.unchanged(Result::Restart);
    Board early;
    early.addPeer();
    early.addRx();
    assert(early.service.begin(early.now, early.owner()));
    early.d[3] = 8;
    early.unchanged(Result::Unsafe);
    Board corrupt;
    corrupt.start();
    corrupt.d[3] = 7;
    corrupt.unchanged(Result::Unsafe);
    Board fatal;
    assert(fatal.service.begin(fatal.now, fatal.owner()));
    fatal.addPeer();
    fatal.in[9] = Smp2p::Fatal;
    fatal.unchanged(Result::Fatal);
    Board m;
    m.addPeer();
    m.addRx();
    assert(m.service.begin(m.now, m.owner()));
    m.in[9] = Smp2p::Ready;
    m.deliver = false;
    assert(m.tick() == Result::LinkLost && m.kicks == 1 && m.d[1] == 8);
    m.stopped(Result::LinkLost); // A visible VERSION is never replayed.
}

static void budgets() {
    Board wait;
    assert(wait.service.begin(wait.now, wait.owner()));
    wait.unchanged(Result::Waiting, PeerService::ReadyMs - 1);
    wait.addPeer();
    wait.unchanged(Result::Timeout);
    Board rx;
    rx.addPeer();
    assert(rx.service.begin(rx.now, rx.owner()));
    rx.in[9] = Smp2p::Ready;
    rx.unchanged(Result::Waiting, PeerService::ReadyMs - 1);
    rx.addRx();
    rx.unchanged(Result::Timeout, PeerService::QueryMs);
    Board stalled;
    stalled.start();
    stalled.channel();
    stalled.push({stalled.DSP | glink::Data, 1}); // A partial reply never extends the deadline.
    stalled.unchanged(Result::Waiting, PeerService::QueryMs - 2);
    stalled.unchanged(Result::Timeout);
    Board busy;
    busy.start();
    for (unsigned i = 0; i <= PeerService::Burst; ++i) busy.push({glink::ReadNotif, 0});
    const auto steps = busy.service.report().steps;
    assert(busy.tick() == Result::Waiting && busy.service.report().steps == steps + PeerService::Burst);
    assert(busy.d[2] + 8 == busy.d[3]);
    busy.now.ms -= 1;
    busy.unchanged(Result::Timeout, 0);
    Board frozen;
    assert(frozen.service.begin(frozen.now, frozen.owner()));
    for (unsigned i = 1; i < PeerService::MaxPolls; ++i) assert(frozen.tick(0) == Result::Waiting);
    frozen.unchanged(Result::Timeout, 0);
}

int main() {
    ownership();
    hazards();
    budgets();
    cycle();
    cycle(Battmgr::Status);
    cycle(Battmgr::Voltage);
    cycle(Battmgr::Fields, true);
}
