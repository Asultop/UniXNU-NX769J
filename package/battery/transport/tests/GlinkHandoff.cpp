// SPDX-License-Identifier: BSD-2-Clause-Patent
// Simulated AP, SMP2P and ADSP producer. No device mapping or PAS calls.
#include "../GlinkHandoff.h"
#include "Smp2pEdge.h"
#include <initializer_list>

using namespace nx769j_power;
using Step = GlinkHandoff::Step;
using Result = Battmgr::Result;
constexpr unsigned AP = 1u << 16, DSP = 7u << 16;
static uint32_t before[SmemSize / 4];

struct Board : Smp2pEdge {
    GlinkHandoff link;
    GlinkHandoff::Proof proof{8, 1, NX769J_CHARGER_MAGIC, 'a', {}};
    GlinkHandoff::Stamp now{8, 100};
    Result event{};

    static bool notify(void *ctx, uint32_t client, uint32_t signal) {
        auto &b = *static_cast<Smp2pEdge *>(ctx);
        assert(!b.held && b.releases && client == 3);
        if (signal == 2) {
            ++b.bells;
            return b.signalOk;
        }
        return MappedEdge::ring(static_cast<MappedEdge *>(&b), client, signal);
    }
    bool bind() {
        auto o = smpOwner();
        o.doorbell = notify;
        return link.bind(now.generation, o, proof);
    }
    Step tick() {
        ++now.ms;
        return link.service(now, event);
    }
    void appendPeerFirst() {
        in = ap;
        item(Ap, 443, 344, 4);
        part[3] = Free + 360;
        in[0] = 0x504d5324;
        in[1] = 0x101;
        in[2] = 2;
        in[3] = 0x10010;
        std::memcpy(in + 5, "slave-kernel", 13);
    }
    bool capture() {
        SmemWindow window{mem, sizeof(mem)};
        auto reader = window.reader();
        return nx769j_capture_glink_low(&reader, &proof.Baseline);
    }
    void push(std::initializer_list<uint32_t> words) {
        for (auto w : words) {
            rx[d[3] / 4] = w;
            d[3] = (d[3] + 4) % RxSize;
            assert(d[3] != d[2]);
        }
    }
    void denied() {
        std::memcpy(before, mem, sizeof(mem));
        assert(!bind() && !link.bound() && !held && !bells && !kicks);
        assert(!std::memcmp(before, mem, sizeof(mem)));
        assert(tick() == Step::Stale && !bind());
    }
    void lost() {
        const auto n = kicks;
        std::memcpy(before, mem, sizeof(mem));
        assert(tick() == Step::Reconnect && event == Result::Ignored);
        assert(!std::memcmp(before, mem, sizeof(mem)) && !held && kicks == n);
        assert(!link.bound() && !link.fresh(now) && tick() == Step::Stale && !bind());
    }
};

static void cycle() {
    Board b;
    assert(!b.capture() && !b.proof.Baseline.Offset);
    assert(b.bind() && b.bells == 1 && !b.kicks && !b.ap[9]);
    assert(!std::memcmp(b.ap + 5, "master-kernel", 14));
    assert(b.tick() == Step::Progress && b.kicks == 1 && b.d[1] == 8);
    assert(b.tx[0] == (AP | glink::Version) && b.tx[1] == glink::Reuse);
    b.d[0] = 8;
    b.addPeer();
    assert(b.tick() == Step::Idle);
    b.addRx();
    b.push({AP | glink::VersionAck, glink::Reuse, DSP | glink::Open, 19, 0, 0, 0, 0, 0, 0});
    std::memcpy(b.rx + 4, BatteryTransport::Channel, sizeof(BatteryTransport::Channel));
    b.push({AP | glink::OpenAck, 0, DSP | glink::Intent, 1, 256, 73});
    assert(b.tick() == Step::Idle && !b.d[2] && b.kicks == 1);
    b.in[9] = Smp2p::Ready | Smp2p::Handover;
    for (unsigned i = 0; i < 6; ++i) assert(b.tick() == Step::Progress);
    assert(b.link.up() && !b.link.queriesStarted() && b.d[1] == 168 && b.d[2] == b.d[3]);
    assert(b.tx[30] == (AP | glink::Data) && b.tx[32] == 28 && !b.tx[33]);
    assert(b.tx[34] == 0x800a && b.tx[35] == 2 && b.tx[36] == 4);
    for (unsigned i = 37; i < 42; ++i) assert(!b.tx[i]);
    b.d[0] = b.d[1];
    b.push({DSP | glink::DoneReuse, 73, DSP | glink::Data, 1, 12, 0, 0x800a, 2, 4, 0});
    for (unsigned i = 0; i < 3; ++i) assert(b.tick() == Step::Progress);
    assert(b.link.queriesStarted() && b.d[1] == 216);
    assert(b.tx[2] == (DSP | glink::OpenAck) && b.tx[4] == (AP | glink::Open));
    constexpr uint32_t values[] = {
        6734, 1, 1, 1, 4300000, 2750, 4500000, 3000000, 4900000, 5000000,
        80, 2, 4500000, 1, 3600, 0, 9000000, 0, 9000000, 3000000, 2500000,
        6, 6, 3100, 8, 1, 0, 1, 1
    };
    static_assert(sizeof(values) / sizeof(*values) == Battmgr::Fields);
    for (unsigned i = 0; i < Battmgr::Fields; ++i) {
        const auto *get = b.tx + (b.d[1] - 40) / 4;
        assert(get[0] == (AP | glink::Data) && get[1] == 73 && get[2] == 24 && !get[3]);
        assert(get[4] == 0x800a && get[5] == 1 && (get[6] == 0x30 || get[6] == 0x32));
        assert(!get[7] && !get[9]);
        b.d[0] = b.d[1];
        b.push({DSP | glink::DoneReuse, 73, DSP | glink::Data, 1, 24, 0,
                0x800a, 1, get[6], get[8], values[i], 0});
        assert(b.tick() == Step::Progress && b.tick() == Step::Progress);
        if (i + 1 < Battmgr::Fields) assert(b.tick() == Step::Progress);
    }
    assert(b.event == Result::Done);
    const auto *sample = b.link.fresh(b.now);
    assert(sample && sample->value[Battmgr::Current] == 4500000 && !sample->value[Battmgr::UsbCurrent]);
    assert(!b.link.refresh(7) && b.link.refresh(8) && b.tick() == Step::Progress);
    b.denyAt = b.grants + 1;
    assert(!b.link.fresh(b.now) && !b.link.bound());
}

static void largePmicIntent() {
    Board b;
    assert(b.bind() && b.tick() == Step::Progress);
    b.d[0] = b.d[1];
    b.addPeer();
    assert(b.tick() == Step::Idle);
    b.in[9] = Smp2p::Ready;
    b.addRx();
    b.item(b.Rx, 480, 4096);
    b.part[3] = b.Rx + 4096 - b.Part;
    b.push({AP | glink::VersionAck, glink::Reuse, DSP | glink::Open, 19, 0, 0, 0, 0, 0, 0});
    std::memcpy(b.rx + 4, BatteryTransport::Channel, sizeof(BatteryTransport::Channel));
    // A peer requests an Android-sized credit immediately after opening.
    b.push({AP | glink::OpenAck, 0, DSP | glink::IntentRequest, 1024});
    for (unsigned i = 0; i < 4; ++i) assert(b.tick() == Step::Progress);
    assert(b.link.up() && b.d[1] == 72 && b.tx[12] == (AP | glink::Intent));
    assert(b.tx[13] == 1 && b.tx[14] == 1024 && b.tx[15] == 1);
    assert(b.tx[16] == (AP | glink::IntentAck) && b.tx[17] == 1);
    b.push({DSP | glink::Intent, 1, 24, 73});
    for (unsigned i = 0; i < 3; ++i) assert(b.tick() == Step::Progress);
    assert(b.link.queriesStarted() && b.d[1] == 176 && b.tx[42] == 4);
    b.d[0] = b.d[1];
    // A valid-looking prefix in an unrelated long packet must never
    // complete the pending GET. Wait for the last word before RX_DONE.
    auto *frame = b.rx + b.d[3] / 4;
    const uint32_t prefix[] = {DSP | glink::Data, 1, 1024, 0, 0x800a, 1, 0x30, 4, 10000, 0};
    std::memcpy(frame, prefix, sizeof(prefix));
    const auto tail = b.d[2];
    b.d[3] += 1032;
    assert(b.tick() == Step::Partial && b.d[2] == tail && b.d[1] == 176);
    b.d[3] += 8;
    assert(b.tick() == Step::Progress && b.d[2] == b.d[3] && b.d[1] == 184);
    assert(b.event == Result::Ignored && b.tx[44] == (AP | glink::DoneReuse));
    const uint32_t real[] = {DSP | glink::Data, 1, 24, 0, 0x800a, 1, 0x30, 4, 4300, 0};
    std::memcpy(b.rx + b.d[3] / 4, real, sizeof(real));
    b.d[3] += sizeof(real);
    assert(b.tick() == Step::Progress && b.event == Result::Next && b.link.up());
}

static void invalid() {
    for (unsigned i = 0; i < 15; ++i) {
        Board b;
        switch (i) {
        case 0: b.proof.Generation++; break;
        case 1: b.proof.Magic = 0; break;
        case 2: b.proof.Slot = 'b'; break;
        case 3: b.proof.Revision = 0; break;
        case 4: b.busy = true; break;
        case 5: b.denyAt = 3; break;
        case 6: b.d[0] = b.d[1] = 8; break;
        case 7: b.addAp(); break;
        case 8: b.appendPeerFirst(); b.in[9] = Smp2p::Ready; assert(!b.capture()); break;
        case 9: b.appendPeerFirst(); assert(b.capture()); b.proof.Baseline.Offset += 8; break;
        case 10: b.appendPeerFirst(); assert(b.capture()); b.proof.Baseline.Words[9] = 2; break;
        case 11: b.appendPeerFirst(); b.in[4] = Smp2p::RestartDone; break;
        case 12: b.item(b.Ap, 478, 32); b.part[3] += 48; break;
        case 13: b.part[4] = b.Free; break;
        case 14: b.d[3] = 8; break;
        }
        b.denied();
    }
    for (unsigned i = 0; i < 8; ++i) {
        Board b;
        assert(b.bind());
        b.addPeer();
        assert(b.tick() == Step::Progress);
        b.in[9] = Smp2p::Ready;
        assert(b.tick() == Step::Idle);
        switch (i) {
        case 0: b.in[9] = 0; break;
        case 1: b.in[9] |= Smp2p::Fatal; break;
        case 2: b.in[9] |= Smp2p::StopAck; break;
        case 3: b.d[1] += 8; break;
        case 4: b.ap[9] = 1; break;
        case 5: b.now.ms += Battmgr::FreshMs; break;
        case 6: b.in[1] = 1; break;
        case 7: b.addRx(); b.d[3] = b.RxSize; break;
        }
        b.lost();
    }
}

int main() {
    invalid();
    cycle();
    largePmicIntent();
    // The remote peer may publish 443 and Ready between PIL and XNU.
    // Only a verified empty allocation tail can date that first sample.
    for (unsigned i = 0; i < 10; ++i) {
        Board b;
        assert(NxCaptureColdEdge(b.mem, sizeof(b.mem), &b.proof.Baseline));
        b.appendPeerFirst();
        b.in[9] = Smp2p::Ready;
        assert(NxEdgeSnapshot(b.mem, sizeof(b.mem), 0));
        assert(!NxEdgeSnapshot(b.mem, sizeof(b.mem), 1));
        switch (i) {
        case 0:
            assert(b.bind() && b.tick() == Step::Progress);
            b.in[9] = 0;
            b.lost();
            continue;
        case 1: b.proof.Baseline.Words[2] -= 8; break;
        case 2: b.proof.Baseline.Words[84] = 1; break;
        case 3: b.in[9] |= Smp2p::Fatal; break;
        case 4: b.in[9] |= Smp2p::StopAck; break;
        case 5: b.in[4] = Smp2p::RestartDone; break;
        case 6: b.d[0] = 8; break;
        case 7: b.proof.Baseline = {}; break;
        case 8: b.toc[12] = 64; break;
        case 9: b.toc[11] = b.part[1] = 2; break;
        }
        b.denied();
    }
    for (unsigned i = 0; i < 8; ++i) {
        Board b;
        switch (i) {
        case 0: b.d[1] = 8; break;
        case 1: b.d[3] = 8; break;
        case 2: b.addAp(); break;
        case 3: b.appendPeerFirst(); break;
        case 4: b.toc[2] = 2; b.toc[20] = b.Part; b.toc[21] = 32; break;
        case 5: b.part[9] = 24; break;
        case 6: b.part[4] -= 32; break;
        case 7: b.toc[12] = 0; break;
        }
        assert(!NxCaptureColdEdge(b.mem, sizeof(b.mem), &b.proof.Baseline));
        assert(!NxEdgeReceipt(&b.proof.Baseline));
    }
    {
        Board b;
        b.appendPeerFirst();
        assert(b.capture());
        b.in[9] = Smp2p::Ready;
        assert(b.bind());
        assert(b.link.service({7, 1}, b.event) == Step::Stale && !b.kicks);
        assert(b.tick() == Step::Progress && b.tick() == Step::Idle);
        b.addRx();
        b.push({AP | glink::Version, glink::Reuse});
        assert(b.tick() == Step::Progress && b.tx[2] == (AP | glink::VersionAck));
        assert(b.d[1] == 16 && b.d[2] == 8);
    }
    {
        Board b;
        b.appendPeerFirst();
        b.item(b.Peer, 480, b.RxSize);
        b.part[3] += 16 + b.RxSize;
        b.rx = b.mem + b.Peer / 4;
        b.push({AP | glink::Version, glink::Reuse});
        assert(b.bind() && b.tick() == Step::Progress && b.d[1] == 8 && !b.d[2]);
        b.in[9] = Smp2p::Ready;
        assert(b.tick() == Step::Progress && b.d[2] == 8);
    }
    {
        Board b;
        assert(b.bind());
        b.denyAt = b.grants + 6;
        b.lost();
    }
    {
        Board b;
        assert(b.bind());
        b.addPeer();
        b.addRx();
        b.push({AP | glink::VersionAck, 1});
        b.lost(); // No AP VERSION has been published yet.
    }
    {
        Board b;
        assert(b.bind());
        b.addPeer();
        b.onCheck = [](Smp2pEdge &edge) {
            // Peer fails between parsing and the last under-lock check.
            if (edge.grants == 9) edge.in[9] = Smp2p::Fatal;
        };
        assert(b.tick() == Step::Reconnect && !b.d[1] && !b.kicks && !b.held);
    }
    {
        Board b;
        b.unlockOk = false;
        assert(!b.bind() && !b.held && !b.bells && !b.link.bound());
    }
    {
        Board b;
        assert(b.bind());
        b.deliver = false;
        assert(b.tick() == Step::Reconnect && !b.link.bound() && b.kicks == 1);
    }
}
