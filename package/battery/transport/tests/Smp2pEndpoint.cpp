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
    m.ap[19] = expected[19] = 0x80000002;
    assert(e.setStop(1, true) == Result::Ok && e.stopping() && m.action == Action::RequestStop);
    assert(m.ap[19] == 0x80000003 && m.bells == 2);
    assert(e.setStop(1, true) == Result::Ok && m.bells == 2);
    assert(e.setStop(1, false) == Result::Ok && !e.stopping() && m.action == Action::ClearStop);
    assert(m.bells == 3 && !std::memcmp(before, m.mem, sizeof(before)));
    assert(e.setStop(1, false) == Result::Ok && m.bells == 3 && m.releases == m.attempts);
    e.disconnect(1);
    assert(e.prepare(2, m.smpOwner()) == Result::Ok && !std::memcmp(before, m.mem, sizeof(before)));
}

static void handshake() {
    Edge m;
    Endpoint e;
    Smp2p::Event event{};
    assert(e.prepare(1, m.smpOwner()) == Result::Ok);
    m.item(m.Peer, 443, 344, 4);
    m.part[3] += 360;
    assert(e.service(1, event) == Result::Waiting && !event.valid && m.bells == 1);
    m.in[0] = 0x504d5324;
    m.in[1] = 0x101;
    m.in[2] = 2;
    m.in[3] = 16;
    assert(e.service(1, event) == Result::Waiting && event.valid && !event.hasSlave);
    std::memcpy(m.in + 5, "slave-kernel", 13);
    m.in[3] = 0x10010;
    m.in[9] = Smp2p::Ready;
    assert(e.service(1, event) == Result::Ok && !event.ready);
    m.in[9] = 0;
    assert(e.service(1, event) == Result::Ok && !event.ready);
    m.in[9] = Smp2p::Ready;
    assert(e.service(1, event) == Result::Ok && event.ready && m.bells == 1);
    m.ap[4] = 0x80;
    m.in[4] = Smp2p::RestartDone;
    assert(e.service(1, event) == Result::Ok && event.restart && !event.ready && m.ap[4] == 0x82);
    assert(e.service(1, event) == Result::Ok && !event.restart && !event.ready && m.bells == 2);
    m.in[4] = 0;
    assert(e.service(1, event) == Result::Ok && event.restart && m.ap[4] == 0x80 && m.bells == 3);
    assert(e.setStop(1, true) == Result::Ok && m.ap[9] == 1);
    m.in[9] |= Smp2p::StopAck;
    assert(e.service(1, event) == Result::Ok && (event.value & Smp2p::StopAck) && !event.ready);
    assert(e.setStop(1, false) == Result::Ok && !m.ap[9] && m.bells == 5);
    m.in[1] = 1; m.in[4] = 1;
    assert(e.service(1, event) == Result::Ok && m.ap[1] == 1 && m.ap[4] == 0x80 && m.bells == 6);
    assert(e.service(1, event) == Result::Ok && m.bells == 6 && m.attempts == m.releases);
    std::memset(m.in, 0, 340);
    assert(e.service(1, event) == Result::Invalid && !event.valid && !e.bound() && m.bells == 6);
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
    faults();
}
