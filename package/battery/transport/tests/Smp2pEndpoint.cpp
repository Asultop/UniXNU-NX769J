// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Smp2pEdge.h"

using namespace nx769j_power;
using Edge = Smp2pEdge;
using Endpoint = Smp2pEndpoint;
using Result = Endpoint::Result;
using Action = Endpoint::Action;
static uint32_t before[SmemSize / 4];

static void verifyLayout() {
    Edge m;
    SmemWindow window{m.mem, sizeof(m.mem)};
    auto reader = window.reader();
    Smp2pLayout s;
    assert(s.scan(reader) && !s.in && !s.out && s.part.uncached == m.Free);
    assert(reader.reads < 128);
    m.addAp();
    m.addPeer();
    reader = window.reader();
    assert(s.scan(reader) && s.in == m.Peer && s.out == m.Ap);
    reader = window.reader(reader.reads - 1);
    assert(!s.scan(reader) && reader.error == HoujiSmemBudget && !s.part.offset && !s.in && !s.out);
    reader = window.reader();
    reader.size -= 4096;
    assert(!s.scan(reader) && !reader.reads);
    m.toc[11] = m.part[1] = 2; // opposite host order
    reader = window.reader();
    assert(s.scan(reader) && s.out == m.Ap);
}

static void allocation() {
    Edge m;
    Endpoint e;
    std::memset(m.ap - 4, 0x5a, 360);
    m.ap[86] = 0x12345678;
    m.d[5] = 0xffffffff;
    m.tx[0] = 0xccccbbbb;
    std::memcpy(before, m.mem, sizeof(before));
    assert(e.prepare(1, m.smpOwner()) == Result::Ok && e.bound() && e.offset() == 0x1a3070);
    assert(m.bells == 1 && m.attempts == 1 && m.releases == 1 && !m.held);
    assert(m.action == Action::Prepare && m.part[3] == m.Free + 360);
    uint32_t *expect = before + m.Ap / 4;
    before[m.Part / 4 + 3] += 360;
    std::memset(expect - 4, 0, 360);
    expect[-4] = 429u << 16 | 0xa5a5; expect[-3] = 344; expect[-2] = 4;
    expect[0] = 0x504d5324; expect[1] = 0x101; expect[2] = 2u << 16; expect[3] = 0x10010;
    std::memcpy(expect + 5, "master-kernel", 14);
    assert(!std::memcmp(m.mem, before, sizeof(before)));
    SmemWindow window{m.mem, sizeof(m.mem)};
    auto reader = window.reader();
    Survey survey{};
    assert(!survey.scan(reader) && survey.valid == 14 && survey.sizes[Survey::Out] == 340);
    assert(survey.txLayout() && !survey.fifoLayout());
    Smp2p::Event event{};
    assert(e.service(1, event) == Result::Waiting && !event.valid && m.bells == 1);
    assert(e.prepare(2, m.smpOwner()) == Result::Stale);
    e.disconnect(2);
    assert(e.bound());
    e.disconnect(1);
    assert(!e.bound() && !e.offset() && e.prepare(1, m.smpOwner()) == Result::Stale);
    assert(e.prepare(2, m.smpOwner()) == Result::Ok && m.bells == 1);
    assert(!std::memcmp(m.mem, before, sizeof(before)));
}

static void permissions() {
    Edge m;
    Endpoint e;
    std::memcpy(before, m.mem, sizeof(before));
    assert(e.prepare(0, m.smpOwner()) == Result::Stale);
    for (unsigned i = 0; i < 11; ++i) {
        auto o = m.smpOwner();
        switch (i) {
        case 0: o.smem = nullptr; break;
        case 1: o.bytes -= 4; break;
        case 2: o.bytes += 4; break;
        case 3: o.smem = reinterpret_cast<uint32_t *>(reinterpret_cast<uint8_t *>(m.mem) + 1); break;
        case 4: o.physical += 4096; break;
        case 5: o.allows = nullptr; break;
        case 6: o.tryLock = nullptr; break;
        case 7: o.unlock = nullptr; break;
        case 8: o.doorbell = nullptr; break;
        case 9: o.smem = reinterpret_cast<uint32_t *>(UINTPTR_MAX - 3); break;
        case 10: o.bytes = size_t(0x100000000ULL + SmemSize); break;
        }
        assert(e.prepare(1, o) == Result::Invalid && !m.grants && !m.attempts);
    }
    m.denyAt = 1;
    assert(e.prepare(1, m.smpOwner()) == Result::Denied && !m.attempts);
    m.busy = true;
    assert(e.prepare(1, m.smpOwner()) == Result::Busy && !m.releases && m.attempts == 1);
    m.busy = false;
    m.denyAt = m.grants + 2;
    assert(e.prepare(1, m.smpOwner()) == Result::Denied && m.releases == 1 && !m.held);
    assert(!m.bells && !e.bound() && !std::memcmp(m.mem, before, sizeof(before)));
    assert(e.prepare(2, m.smpOwner()) == Result::Ok);
    const unsigned tries = m.attempts;
    assert(e.setStop(1, true) == Result::Stale && m.attempts == tries);
    m.denyAt = m.grants + 1;
    assert(e.setStop(2, true) == Result::Denied && !e.bound() && !m.ap[9] && m.attempts == tries);
}

static void corrupt() {
    for (unsigned i = 0; i < 25; ++i) {
        Edge m;
        Endpoint e;
        auto expected = Result::Invalid;
        if (i >= 10) m.addAp();
        switch (i) {
        case 0: m.toc[0] ^= 1; break;
        case 1: m.toc[2] = 85; break;
        case 2: m.toc[11] = m.part[1] = 3; break;
        case 3: m.toc[8] = m.Table - 8; break;
        case 4: m.toc[2] = 2; m.toc[20] = m.Part; m.toc[21] = 64; break; // overlap
        case 5: m.toc[2] = 2; m.toc[20] = 4096; m.toc[21] = 64; m.toc[23] = 2; break;
        case 6: m.tx[-3] = 0xffffffff; break;
        case 7: m.part[4] -= 32; break; // partial cached header
        case 8: m.part[2] = m.toc[9] = m.part[4] = m.Free + 352; expected = Result::NoSpace; break;
        case 9: m.part[3] += 8; break;
        case 10: m.ap[-2] = 5; break; // short
        case 11: m.ap[-2] = 0; break; // oversized
        case 12: m.ap[-4] ^= 1; break;
        case 13: m.ap[0] ^= 1; break;
        case 14: m.ap[1] = 2; break;
        case 15: m.ap[2] = 2; break;
        case 16: m.ap[3] = 0x110010; break;
        case 17: m.ap[3] = 15; break;
        case 18: m.ap[9] = 1; break; // dirty unused slot
        case 19: m.ap[3] = 0x20010; std::memcpy(m.ap + 5, "master-kernel", 14);
                 std::memcpy(m.ap + 10, "master-kernel", 14); break;
        case 20: m.ap[3] = 0x10010; std::memcpy(m.ap + 5, "master-kernel", 14); m.ap[9] = 1; break;
        case 21: m.addPeer(); m.in[-4] = 429u << 16 | 0xa5a5; break;
        case 22: m.addPeer(); m.in[9] = Smp2p::Ready; break;
        case 23: m.ap[3] = 0x100010; std::memset(m.ap + 5, 'x', 320); expected = Result::NoSpace; break;
        case 24: m.addPeer(); m.in[2] = 0; break;
        }
        std::memcpy(before, m.mem, sizeof(before));
        assert(e.prepare(1, m.smpOwner()) == expected && !e.bound());
        assert(m.releases == 1 && !m.held && !m.bells && !std::memcmp(m.mem, before, sizeof(before)));
    }
}

static void cached() {
    for (unsigned i = 0; i < 4; ++i) {
        Edge m;
        Endpoint e;
        m.part[4] = m.Free + (i == 1 ? 352 : 360);
        auto *slot = m.mem + (m.Table - 32) / 4;
        slot[0] = ((i == 2 ? 429u : 617u) << 16) | 0xa5a5;
        slot[1] = m.part[2] - 32 - m.part[4];
        if (i == 3) slot[1] += 4;
        slot[-1] = 0x12345678;
        std::memcpy(before, m.mem, sizeof(before));
        auto rc = e.prepare(7, m.smpOwner());
        if (!i) {
            assert(rc == Result::Ok && m.part[3] == m.part[4] && m.bells == 1);
            const auto start = m.Part + m.part[4];
            assert(!std::memcmp(before + start / 4, m.mem + start / 4, SmemSize - start));
        } else {
            assert(rc == (i == 1 ? Result::NoSpace : Result::Invalid));
            assert(!m.bells && !std::memcmp(before, m.mem, sizeof(before)));
        }
        assert(m.releases == 1 && !m.held);
    }
}

static void preserve() {
    Edge m;
    Endpoint e;
    m.addAp();
    m.ap[3] = 0x20010;
    m.ap[4] = 0x80;
    std::memcpy(m.ap + 5, "sleepstate", 11);
    std::memcpy(m.ap + 10, "rdbg", 5);
    m.ap[9] = 0xdeadbeef; m.ap[14] = 42;
    std::memcpy(before, m.mem, sizeof(before));
    assert(e.prepare(1, m.smpOwner()) == Result::Ok && m.bells == 1);
    auto *expected = before + m.Ap / 4;
    expected[3] = 0x30010;
    std::memcpy(expected + 15, "master-kernel", 14);
    assert(!std::memcmp(before, m.mem, sizeof(before)));
    m.ap[19] = 0x80000002;
    assert(e.setStop(1, true) == Result::Waiting && !e.stopping() && m.bells == 1);
    m.addPeer();
    std::memcpy(before, m.mem, sizeof(before));
    assert(e.setStop(1, true) == Result::Ok && e.stopping() && m.action == Action::RequestStop);
    assert(m.ap[19] == 0x80000003 && m.bells == 2);
    assert(e.setStop(1, true) == Result::Ok && m.bells == 2);
    assert(e.setStop(1, false) == Result::Ok && !e.stopping() && m.action == Action::ClearStop);
    assert(e.lifecycle().cleared && !e.lifecycle().stopAck);
    assert(m.bells == 3 && !std::memcmp(before, m.mem, sizeof(before)));
    assert(e.setStop(1, false) == Result::Ok && m.bells == 3 && m.releases == m.attempts);
    e.disconnect(1);
    assert(e.prepare(2, m.smpOwner()) == Result::Ok && !std::memcmp(before, m.mem, sizeof(before)));
    assert(e.lifecycle().baseline && !e.lifecycle().cleared && !e.lifecycle().stopAck);
}

static void handshake() {
    Edge m;
    Endpoint e;
    Smp2p::Event event{};
    assert(e.prepare(1, m.smpOwner()) == Result::Ok);
    m.item(m.Peer, 443, 344, 4);
    m.part[3] += 360;
    assert(e.service(1, event) == Result::Waiting && !event.valid && m.bells == 1);
    assert(e.setStop(1, true) == Result::Waiting && !m.ap[9]);
    m.in[0] = 0x504d5324;
    m.in[1] = 0x101;
    m.in[2] = 2;
    m.in[3] = 16;
    assert(e.service(1, event) == Result::Waiting && event.valid && !event.hasSlave);
    assert(e.setStop(1, true) == Result::Waiting && !e.lifecycle().baseline && !m.ap[9]);
    std::memcpy(m.in + 5, "slave-kernel", 13);
    m.in[3] = 0x10010;
    m.in[9] = Smp2p::Ready | Smp2p::Handover;
    assert(e.service(1, event) == Result::Ok && !event.ready);
    assert(!e.lifecycle().baseline && !e.lifecycle().handover && !event.changed);
    assert(e.setStop(1, true) == Result::Waiting && !m.ap[9]);
    m.in[9] = 0;
    assert(e.service(1, event) == Result::Ok && !event.ready);
    m.in[9] = Smp2p::Ready;
    assert(e.service(1, event) == Result::Ok && event.ready && m.bells == 1);
    m.ap[4] = 0x80;
    m.in[4] = Smp2p::RestartDone;
    assert(e.service(1, event) == Result::PeerFault && event.restart && !event.ready && m.ap[4] == 0x82);
    assert(e.service(1, event) == Result::PeerFault && !event.restart && !event.ready && m.bells == 2);
    m.in[4] = 0;
    assert(e.service(1, event) == Result::PeerFault && event.restart && m.ap[4] == 0x80 && m.bells == 3);
    assert(e.setStop(1, true) == Result::PeerFault && e.lifecycle().lost && !m.ap[9]);
    m.in[1] = 1; m.in[4] = 1;
    assert(e.service(1, event) == Result::PeerFault && m.ap[1] == 1 && m.ap[4] == 0x80 && m.bells == 4);
    assert(e.service(1, event) == Result::PeerFault && m.bells == 4 && m.attempts == m.releases);
    std::memset(m.in, 0, 340);
    assert(e.service(1, event) == Result::Invalid && !event.valid && !e.bound() && m.bells == 4);
}

static void startup() {
    const uint32_t both = Smp2p::Ready | Smp2p::Handover;
    const uint32_t first[] = {Smp2p::Handover, Smp2p::Ready, both, both | Smp2p::Fatal};
    for (auto bits : first) {
        Edge m;
        Endpoint e;
        Smp2p::Event event{};
        m.addAp();
        m.addPeer();
        assert(e.prepare(1, m.smpOwner()) == Result::Ok && e.lifecycle().baseline);
        const auto &s = e.lifecycle();
        m.in[9] = bits;
        if (bits & Smp2p::Fatal) {
            assert(e.service(1, event) == Result::PeerFault && s.fatal && !s.ready && !s.handover);
            m.in[9] = 0;
            assert(e.service(1, event) == Result::PeerFault && s.fatal && !event.ready);
            assert(e.setStop(1, true) == Result::PeerFault && !m.ap[9]);
            continue;
        }
        assert(e.service(1, event) == Result::Ok && event.changed == bits);
        assert(s.ready == bool(bits & Smp2p::Ready) && s.handover == bool(bits & Smp2p::Handover));
        m.in[9] = bits == Smp2p::Handover ? Smp2p::Ready : both; // Handover may be a pulse.
        assert(e.service(1, event) == Result::Ok && event.ready && s.ready && s.handover);
        assert(e.service(1, event) == Result::Ok && !event.changed && s.handover && m.bells == 1);
        m.in[9] = 0;
        assert(e.service(1, event) == Result::PeerFault && s.lost && !s.ready);
        m.in[9] = both;
        assert(e.service(1, event) == Result::PeerFault && !event.ready && !s.ready);
    }
}

static void stopAck() {
    Edge m;
    Endpoint e;
    Smp2p::Event event{};
    assert(e.prepare(3, m.smpOwner()) == Result::Ok);
    m.addPeer();
    m.in[3] = 0x20010;
    std::memcpy(m.in + 10, m.in + 5, 20);
    std::memcpy(m.in + 5, "other\0", 6);
    m.in[9] = Smp2p::StopAck;
    assert(e.service(3, event) == Result::Ok && event.slot == 1 && e.lifecycle().slot == 1);
    m.in[14] = Smp2p::Ready;
    assert(e.service(3, event) == Result::Ok && event.ready);
    m.in[14] |= 0x100; // Capture the request-time word even without another service call.
    assert(e.setStop(3, true) == Result::Ok && e.stopping() && m.ap[9] == 1);
    const auto &s = e.lifecycle();
    assert(!s.ready && !s.stopAck && !s.cleared && s.stopBaseline == 0x102);
    m.in[14] = 0x100 | Smp2p::StopAck; // Ready may fall with the immediate ACK.
    assert(e.setStop(3, true) == Result::Ok && !s.stopAck && m.bells == 2);
    assert(e.service(2, event) == Result::Stale && !event.valid && !s.stopAck);
    assert(e.setStop(4, false) == Result::Stale && e.stopping() && m.ap[9] == 1);
    m.busy = true;
    assert(e.service(3, event) == Result::Busy && !event.valid && !s.stopAck);
    m.busy = false;
    assert(e.service(3, event) == Result::Ok && event.changed == (Smp2p::Ready | Smp2p::StopAck));
    assert(s.stopAck && s.stopValue == 0x108 && !event.ready && !s.cleared);
    assert(e.service(3, event) == Result::Ok && !event.changed && s.stopAck);
    m.in[14] = 0;
    assert(e.service(3, event) == Result::Ok && s.stopAck && s.stopValue == 0x108);
    assert(e.setStop(3, false) == Result::Ok && !e.stopping() && !m.ap[9] && s.cleared && s.stopAck);
    assert(e.setStop(3, true) == Result::Stale && m.bells == 3 && !m.ap[9]);
    e.disconnect(3);
    assert(!s.baseline && !s.ready && !s.stopAck && !s.cleared && s.slot == Smp2p::MaxEntries);
}

static void stopBaseline() {
    for (unsigned i = 0; i < 6; ++i) {
        Edge m;
        Endpoint e;
        Smp2p::Event event{};
        assert(e.prepare(1, m.smpOwner()) == Result::Ok);
        m.addPeer();
        assert(e.service(1, event) == Result::Ok && e.lifecycle().baseline);
        switch (i) {
        case 0: m.in[9] = Smp2p::StopAck; break;
        case 1: m.in[9] = Smp2p::Fatal; break;
        case 2: m.in[4] = Smp2p::RestartDone; break;
        case 3: m.in[3] = 16; break;
        case 4: m.onCheck = [](Edge &x) { x.in[9] = Smp2p::StopAck; }; break;
        case 5: m.in[9] = Smp2p::StopAck;
                assert(e.service(1, event) == Result::PeerFault && !e.lifecycle().stopAck);
                m.in[9] = 0; break;
        }
        assert(e.setStop(1, true) == (i == 4 ? Result::Invalid : Result::PeerFault));
        assert(!e.stopping() && !e.lifecycle().stopAck && !m.ap[9] && m.bells == 1 && m.attempts == m.releases);
    }
}

static void stopContinuity() {
    for (unsigned i = 0; i < 11; ++i) {
        Edge m;
        Endpoint e;
        Smp2p::Event event{};
        assert(e.prepare(1, m.smpOwner()) == Result::Ok);
        m.addPeer();
        assert(e.setStop(1, true) == Result::Ok && m.ap[9] == 1);
        assert(e.service(1, event) == Result::Ok && !e.lifecycle().stopAck);
        m.in[9] = Smp2p::StopAck;
        switch (i) {
        case 0: break; // Deadline passed. Clear must never credit a late high.
        case 1: m.in[9] |= Smp2p::Fatal; break;
        case 2: m.in[4] = Smp2p::RestartDone; break;
        case 3: m.in[1] = 1; break;
        case 4: m.in[3] = 16; break;
        case 5: m.in[3] = 0x20010; std::memcpy(m.in + 10, m.in + 5, 20); m.in[5] ^= 1; break;
        case 6: m.in[3] = 0x20010; std::memcpy(m.in + 10, m.in + 5, 20); break;
        case 7: std::memset(m.in, 0, 340); break;
        case 8: m.onCheck = [](Edge &x) { x.in[9] ^= Smp2p::Fatal; }; break;
        case 9: m.in[3] = 0x1000f; break;
        case 10: // Fault after the rising edge but before clear.
            assert(e.service(1, event) == Result::Ok && e.lifecycle().stopAck);
            m.in[9] |= Smp2p::Fatal;
            break;
        }
        if (i && i != 10) {
            assert(e.service(1, event) == Result::PeerFault && e.stopping() && !e.lifecycle().stopAck);
            assert(e.lifecycle().fault() && !event.ready && m.ap[9] == 1);
            m.onCheck = nullptr;
            m.in[9] = Smp2p::StopAck;
            assert(e.service(1, event) == Result::PeerFault && !e.lifecycle().stopAck);
        }
        assert(e.setStop(1, false) == Result::Ok && e.lifecycle().cleared && !m.ap[9] && !e.stopping());
        assert(!e.lifecycle().stopAck && e.lifecycle().fault() == bool(i));
        assert(e.service(1, event) == Result::Stale && !event.valid && !e.lifecycle().stopAck);
        assert(e.setStop(1, true) == Result::Stale && m.attempts == m.releases);
    }
}

static void stopOwnership() {
    for (unsigned i = 0; i < 8; ++i) {
        Edge m;
        Endpoint e;
        auto owner = m.smpOwner();
        if (i == 0) owner.unlock = [](void *ctx, uint32_t index) {
            auto &x = *static_cast<Edge *>(ctx);
            if (x.action == Action::ClearStop) x.ap[9] ^= 1;
            return Edge::release(ctx, index);
        };
        assert(e.prepare(1, owner) == Result::Ok);
        m.addPeer();
        if (i == 1) {
            m.signalOk = false;
            assert(e.setStop(1, true) == Result::NotifyFailed && !e.bound() && m.bells == 2);
            assert(e.setStop(1, false) == Result::Stale && m.ap[9] == 1);
            continue;
        }
        assert(e.setStop(1, true) == Result::Ok && e.stopping());
        m.in[9] = Smp2p::StopAck;
        Smp2p::Event event{};
        assert(e.service(1, event) == Result::Ok && e.lifecycle().stopAck);
        auto expected = Result::Invalid;
        switch (i) {
        case 0: break; // Bad readback after clear.
        case 2: m.ap[9] = 0; break; // Another writer cleared it.
        case 3: m.denyAt = m.grants + 2; expected = Result::Denied; break;
        case 4: m.unlockOk = false; expected = Result::UnlockFailed; break;
        case 5: m.signalOk = false; expected = Result::NotifyFailed; break;
        case 6: m.onCheck = [](Edge &x) { x.ap[9] = 3; }; break;
        case 7: m.part[3] -= 360; break; // Partition continuity lost.
        }
        assert(e.setStop(1, false) == expected && !e.bound() && !e.lifecycle().cleared && !e.lifecycle().stopAck);
        assert(m.bells == (i == 5 ? 3u : 2u) && !m.held && m.attempts == m.releases);
        assert(e.setStop(1, false) == Result::Stale);
    }
}

static void faults() {
    for (unsigned i = 0; i < 7; ++i) {
        Edge m;
        Endpoint e;
        auto expected = Result::Invalid;
        switch (i) {
        case 0: m.unlockOk = false; expected = Result::UnlockFailed; break;
        case 1: m.signalOk = false; expected = Result::NotifyFailed; break;
        case 2: m.denyAt = 3; expected = Result::Denied; break;
        case 3: m.onCheck = [](Edge &x) { x.part[3] += 8; }; break;
        case 4: m.onCheck = [](Edge &x) { x.toc[8] += 4096; }; break;
        case 5: m.addAp(); m.onCheck = [](Edge &x) { x.ap[5] = 1; }; break;
        case 6: m.addAp(); m.addPeer(); m.onCheck = [](Edge &x) { x.in[9] = 2; }; break;
        }
        assert(e.prepare(1, m.smpOwner()) == expected && !e.bound() && !e.offset());
        assert(m.releases == 1 && !m.held && m.bells == unsigned(i == 1));
        assert(e.prepare(1, m.smpOwner()) == Result::Stale);
        if (i < 3) assert(m.ap[3] == 0x10010 && m.part[3] == m.Free + 360); // visible, no rollback
        else assert(m.ap[3] <= 16);
    }
    Edge m;
    Endpoint e;
    m.addAp();
    std::memset(m.ap, 0, 340);
    assert(e.prepare(1, m.smpOwner()) == Result::Ok && m.ap[3] == 0x10010);
    m.busy = true;
    assert(e.setStop(1, true) == Result::Busy && e.bound() && m.releases == 1 && !m.ap[9]);
    m.busy = false;
    m.ap[5] ^= 1;
    assert(e.setStop(1, true) == Result::Invalid && !e.bound() && m.releases == 2 && !m.ap[9]);
}

int main() {
    verifyLayout();
    allocation();
    permissions();
    corrupt();
    cached();
    preserve();
    handshake();
    startup();
    stopAck();
    stopBaseline();
    stopContinuity();
    stopOwnership();
    faults();
}
