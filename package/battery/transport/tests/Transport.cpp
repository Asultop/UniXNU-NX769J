// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Transport.h"
#include "../GlinkHandoff.h"
#include "Smp2pEdge.h"
#include <cassert>
#include <cstring>
#include <initializer_list>

using namespace nx769j_power;
using Step = BatteryTransport::Step;
using Output = BatteryTransport::Output;
using Stamp = BatteryTransport::Stamp;
using Result = Battmgr::Result;

// Independent peer words, including different AP and ADSP channel numbers.
static void put(uint8_t *p, uint32_t v) {
    for (unsigned i = 0; i < 4; ++i) p[i] = uint8_t(v >> (i * 8));
}

static uint32_t get(const uint8_t *p) {
    return p[0] | (p[1] << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}

struct Peer {
    BatteryTransport t;
    Stamp time{1, 100};
    Output out{};
    uint8_t item[340] = {}, wire[512] = {};
    static constexpr uint32_t AP = 0x10000, DSP = 0x270000;

    Peer() {
        put(item, 0x504d5324);
        put(item + 4, 0x101);
        put(item + 8, 2);
        put(item + 12, 0x10010);
        std::memcpy(item + 20, "slave-kernel", 13);
    }

    Smp2p::Event slave(uint32_t bits) {
        put(item + 36, bits);
        return t.smp2p(item, sizeof(item));
    }

    void start() {
        assert(!t.start(time.generation));
        assert(!slave(0).ready && slave(2).ready);
        assert(t.start(time.generation));
        assert(t.poll(time, 8, out) == Step::Progress && out.bytes == 8);
        assert(get(out.tx) == 0x10000 && get(out.tx + 4) == 1);
    }

    Step input(unsigned n, unsigned room = 128) {
        return t.receive(time, {wire, sizeof(wire), 0, n}, room, out);
    }

    Step command(uint32_t header, uint32_t param, unsigned n = 8, unsigned room = 128) {
        put(wire, header);
        put(wire + 4, param);
        return input(n, room);
    }

    void open(bool reuse = true) {
        start();
        negotiate(reuse);
    }

    void negotiate(bool reuse = true) {
        assert(command(0x10000, reuse) == Step::Progress);
        assert(get(out.tx) == 0x10001 && get(out.tx + 4) == reuse);
        assert(command(0x10001, reuse) == Step::Progress);
        std::memcpy(wire + 8, "PMIC_RTR_ADSP_APPS", 19);
        assert(command(DSP | 2, 19, 32) == Step::Progress && out.consumed == 32);
        assert(out.bytes == 40 && get(out.tx) == (DSP | 4) && get(out.tx + 8) == (AP | 2));
        assert(get(out.tx + 12) == 19 && !std::memcmp(out.tx + 16, wire + 8, 19));
        assert(command(AP | 4, 0) == Step::Progress && t.up());
        assert(t.poll(time, 128, out) == Step::Progress && out.bytes == 72);
        assert(get(out.tx) == (AP | 5) && get(out.tx + 4) == 8);
        for (unsigned j = 0; j < 8; ++j) {
            assert(get(out.tx + 8 + j * 8) == 1024 && get(out.tx + 12 + j * 8) == j + 1);
        }
    }

    void offer(uint32_t id = 73) {
        put(wire + 8, 256);
        put(wire + 12, id);
        assert(command(DSP | 5, 1, 16) == Step::Progress);
    }

    void request(uint32_t op, uint32_t property, uint32_t id = 73) {
        assert(t.poll(time, 40, out) == Step::Progress && out.bytes == 40);
        const uint32_t words[] = {AP | 9, id, 24, 0, 0x800a, 1, op, 0, property, 0};
        for (unsigned i = 0; i < 10; ++i) assert(get(out.tx + 4 * i) == words[i]);
        assert(t.poll(time, 40, out) == Step::Idle && !out.bytes);
    }

    void answer(uint32_t op, uint32_t property, int32_t value) {
        const uint32_t words[] = {DSP | 9, 1, 24, 0, 0x800a, 1, op, property, uint32_t(value), 0};
        for (unsigned i = 0; i < 10; ++i) put(wire + 4 * i, words[i]);
    }
};

static const struct { uint8_t op, id; int32_t value; } readings[] = {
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

static void cycle() {
    Peer p;
    p.open();
    p.offer();
    for (unsigned i = 0; i < Battmgr::Fields; ++i) {
        p.request(readings[i].op, readings[i].id);
        assert(p.command(Peer::DSP | 14, 73) == Step::Progress);
        assert(!p.t.fresh(p.time));
        ++p.time.ms;
        p.answer(readings[i].op, readings[i].id, readings[i].value);
        assert(p.input(40) == Step::Progress && p.out.consumed == 40);
        assert(p.out.bytes == 8 && get(p.out.tx) == (Peer::AP | 14) && get(p.out.tx + 4) == 1);
        assert(p.out.event == (i + 1 == Battmgr::Fields ? Result::Done : Result::Next));
    }
    const auto *s = p.t.fresh(p.time);
    assert(s && s->valid == AllValid && s->sampledMs == 101);
    for (unsigned i = 0; i < Battmgr::Fields; ++i) assert(s->value[i] == readings[i].value);
    assert(p.t.fresh({1, 15101}) && !p.t.fresh({1, 15102}));
}

static void creditsAndTimeouts() {
    Peer p;
    p.open();
    assert(p.t.poll(p.time, 0, p.out) == Step::Blocked && !p.out.bytes);
    assert(p.t.poll(p.time, 8, p.out) == Step::Progress && get(p.out.tx) == (Peer::AP | 7));
    assert(get(p.out.tx + 4) == 24);
    assert(p.command(Peer::DSP | 8, 1) == Step::Progress); // Promise alone is not a credit.
    p.time.ms += 3000;
    assert(p.t.poll(p.time, 40, p.out) == Step::Idle && !p.out.bytes);
    for (unsigned i = 0; i < 48; ++i) {
        put(p.wire + 8 + 8 * i, 16);
        put(p.wire + 12 + 8 * i, i + 1);
    }
    assert(p.command(Peer::DSP | 5, 48, 392) == Step::Progress);
    assert(p.t.poll(p.time, 40, p.out) == Step::Idle);
    p.offer();
    p.offer(73);
    assert(p.t.poll(p.time, 39, p.out) == Step::Blocked && !p.out.bytes);
    p.time.ms += 3000;
    p.request(0x30, 4);
    p.offer(73); // Duplicate advertisement cannot release a busy intent.
    p.answer(0x30, 4, 52);
    assert(p.input(40, 7) == Step::Blocked && !p.out.consumed && !p.out.bytes);
    assert(p.input(40, 8) == Step::Progress && p.out.event == Result::Next);
    assert(p.t.poll(p.time, 40, p.out) == Step::Progress && get(p.out.tx) == (Peer::AP | 7));
    assert(p.command(Peer::DSP | 14, 72) == Step::Progress);
    assert(p.t.poll(p.time, 40, p.out) == Step::Idle);
    assert(p.command(Peer::DSP | 14, 73) == Step::Progress);
    p.request(0x30, 2);
    p.time.ms += 1999;
    assert(p.t.poll(p.time, 40, p.out) == Step::Idle);
    ++p.time.ms;
    assert(p.t.poll(p.time, 0, p.out) == Step::Reconnect && p.out.event == Result::Reconnect);
    assert(!p.t.up() && !p.t.start(1) && !p.t.fresh(p.time));
    p.answer(0x30, 2, 1);
    assert(p.input(40) == Step::Stale && !p.out.bytes && !p.out.consumed);
    assert(p.t.start(2));
    assert(p.input(40) == Step::Stale);
    p.time = {2, 200};
    assert(p.t.poll(p.time, 8, p.out) == Step::Progress);
    p.negotiate(false);
    p.t.disconnect(1);
    assert(p.t.up());
    p.offer(0); // Remote IDs are opaque, including zero.
    p.request(0x30, 4, 0);
    assert(p.command(Peer::DSP | 6, 0) == Step::Progress);
    p.answer(0x30, 4, 55);
    assert(p.input(40) == Step::Progress && get(p.out.tx) == (Peer::AP | 6));
    assert(p.t.poll(p.time, 15, p.out) == Step::Blocked);
    assert(p.t.poll(p.time, 16, p.out) == Step::Progress && get(p.out.tx) == (Peer::AP | 5));
    assert(get(p.out.tx + 4) == 1 && get(p.out.tx + 12) == 1);
    assert(p.t.poll(p.time, 40, p.out) == Step::Progress && get(p.out.tx) == (Peer::AP | 7));
    p.t.disconnect(2);
    assert(!p.t.up() && !p.t.start(2));
}

static void wrapAndFragments() {
    Peer p;
    p.open();
    p.offer();
    p.request(0x30, 4);
    p.answer(0x30, 4, 9888);
    // A chunk that crosses the end of an unaligned snapshot. Padding has no meaning.
    put(p.wire + 8, 11);
    put(p.wire + 12, 13);
    uint8_t ring[65] = {};
    for (unsigned i = 0; i < 32; ++i) ring[1 + (40 + i) % 64] = p.wire[i];
    for (unsigned i = 8; i < 32; i += 8) {
        assert(p.t.receive(p.time, {ring + 1, 64, 40, (40 + i) % 64}, 8, p.out) == Step::Partial);
        assert(!p.out.consumed && !p.out.bytes);
    }
    assert(p.t.receive(p.time, {ring + 1, 64, 40, 8}, 0, p.out) == Step::Progress);
    assert(!p.out.bytes && p.out.consumed == 32);
    const uint32_t hint[] = {Peer::DSP | 9, 8, 16, 0, 0x800a, 2, 7, 0x30};
    for (unsigned i = 0; i < 8; ++i) put(p.wire + 4 * i, hint[i]);
    assert(p.input(32) == Step::Progress && p.out.event == Result::Notification);
    assert(get(p.out.tx + 4) == 8 && !p.t.refresh(1));
    p.answer(0x30, 4, 9888);
    std::memmove(p.wire + 16, p.wire + 27, 13);
    put(p.wire + 8, 13);
    put(p.wire + 12, 0);
    assert(p.command(Peer::DSP | 12, 1, 32, 7) == Step::Blocked);
    assert(p.input(32, 8) == Step::Progress && p.out.event == Result::Next);
    assert(p.out.bytes == 8 && get(p.out.tx + 4) == 1);
    p.answer(0x30, 2, 1);
    put(p.wire + 8, 16);
    put(p.wire + 12, 8);
    assert(p.input(32) == Step::Progress); // No GET pending when this began.
    assert(p.command(Peer::DSP | 14, 73) == Step::Progress);
    p.request(0x30, 2);
    put(p.wire + 8, 8);
    put(p.wire + 12, 0);
    put(p.wire + 16, 1);
    put(p.wire + 20, 0);
    assert(p.command(Peer::DSP | 12, 1, 24) == Step::Progress && p.out.event == Result::Ignored);
    p.answer(0x30, 2, 1);
    assert(p.input(40) == Step::Progress && p.out.event == Result::Next);
}

static void channelIsolation() {
    Peer p;
    p.start();
    assert(p.command(0x10001, 0) == Step::Progress && get(p.out.tx) == 0x10000);
    assert(get(p.out.tx + 4) == 0);
    assert(p.command(0x10001, 0) == Step::Progress && !p.out.bytes);
    std::memcpy(p.wire + 8, "IPCRTR", 7);
    assert(p.command(0x330002, 7, 16) == Step::Progress && !p.out.bytes && !p.t.up());
    std::memcpy(p.wire + 8, "PMIC_RTR_ADSP_APPSx", 20);
    assert(p.command(Peer::DSP | 2, 20, 32) == Step::Progress && !p.out.bytes);
    p.wire[26] = 0;
    assert(p.command(Peer::DSP | 2, 0x10013, 24) == Step::Partial);
    assert(p.input(32, 39) == Step::Blocked && !p.out.consumed && !p.out.bytes);
    assert(p.input(32, 40) == Step::Progress && p.out.bytes == 40 && !p.t.up());
    assert(p.command(Peer::DSP | 4, 0) == Step::Progress && !p.t.up());
    p.offer(); // The peer can send intents before our OPEN_ACK.
    assert(p.command(Peer::AP | 4, 0) == Step::Progress && p.t.up());
    assert(p.t.poll(p.time, 71, p.out) == Step::Blocked && !p.out.bytes);
    assert(p.t.poll(p.time, 72, p.out) == Step::Progress && p.out.bytes == 72);
    p.request(0x30, 4);
    p.answer(0x30, 4, 55);
    assert(p.command(0x330009, 1, 40) == Step::Progress && !p.out.bytes);
    assert(p.command(Peer::DSP | 9, 1, 40) == Step::Progress && p.out.event == Result::Next);
    assert(p.command(13, 0) == Step::Progress && p.out.readNotif && !p.out.bytes);
    assert(p.command(0x330003, 0) == Step::Progress && !p.out.readNotif && p.t.up());
    assert(p.command(Peer::DSP | 3, 0, 8, 15) == Step::Blocked && !p.out.consumed && !p.t.up());
    assert(p.t.poll(p.time, 40, p.out) == Step::Idle && !p.out.bytes);
    assert(p.input(8, 16) == Step::Reconnect && p.out.bytes == 16 && p.out.consumed == 8);
    assert(get(p.out.tx) == (Peer::DSP | 11) && get(p.out.tx + 8) == (Peer::AP | 3));
}

static void invalidWire() {
    Peer p;
    p.start();
    for (const GlinkRx bad : {GlinkRx{nullptr, 128, 0, 8}, GlinkRx{p.wire, 128, 0, 128},
                             GlinkRx{p.wire, 128, 4, 8}, GlinkRx{p.wire, size_t(-1), 0, 8},
                             GlinkRx{p.wire, 127, 8, 16}}) {
        assert(p.t.receive(p.time, bad, 72, p.out) == Step::Corrupt && !p.out.consumed);
        assert(p.t.start(++p.time.generation));
    }
    for (unsigned test = 0; test < 15; ++test) {
        Peer q;
        q.open();
        q.offer();
        q.request(0x30, 4);
        q.answer(0x30, 4, 15);
        Step step;
        switch (test) {
        case 0: step = q.command(99, 0); break;
        case 1: step = q.command(Peer::DSP | 2, 0); break;
        case 2: step = q.command(Peer::DSP | 2, 0xffff); break;
        case 3: step = q.command(Peer::DSP | 5, 0xffffffff); break;
        case 4: step = q.command(Peer::DSP | 9, 0, 40); break;
        case 5: step = q.command(Peer::DSP | 9, 9, 40); break;
        case 6: step = q.command(Peer::DSP | 12, 1, 40); break;
        case 7: put(q.wire + 8, 0); step = q.input(16); break;
        case 8: put(q.wire + 8, 0xffffffff); step = q.input(16); break;
        case 9: put(q.wire + 12, 0xffffffff); step = q.input(40); break;
        case 10: put(q.wire + 8, 1025); step = q.input(280); break;
        case 11: put(q.wire + 12, 1001); step = q.input(40); break;
        case 12: put(q.wire + 8, 128); put(q.wire + 12, 73); step = q.command(Peer::DSP | 5, 1, 16); break;
        case 13: case 14:
            put(q.wire + 12, 10);
            assert(q.input(40) == Step::Progress && !q.out.bytes);
            put(q.wire + 12, 0);
            step = q.command(Peer::DSP | (test == 13 ? 9 : 12), 1, 40);
            break;
        default: assert(false); return;
        }
        assert(step == Step::Corrupt && !q.out.bytes && !q.out.consumed && !q.t.up());
        assert(q.input(40) == Step::Stale && !q.t.start(1));
    }
}

static void filtersAndReset() {
    Peer p;
    p.open();
    p.offer();
    p.request(0x30, 4);
    p.answer(0x30, 4, 55);
    assert(p.t.receive({2, 200}, {p.wire, 512, 0, 40}, 8, p.out) == Step::Stale);
    assert(p.t.receive({1, 99}, {p.wire, 512, 0, 40}, 8, p.out) == Step::Stale);
    for (unsigned i : {16u, 20u, 24u, 28u}) {
        p.wire[i] ^= 1;
        assert(p.input(40) == Step::Progress && p.out.event == Result::Ignored && p.out.bytes == 8);
        p.wire[i] ^= 1;
    }
    assert(p.input(40) == Step::Progress && p.out.event == Result::Next);
    assert(p.input(40) == Step::Progress && p.out.event == Result::Ignored);
    put(p.item + 16, 1);
    assert(p.slave(2).restart && !p.t.up());
    assert(!p.t.start(2) && !p.t.fresh(p.time));
    assert(!p.slave(0).ready && p.slave(2).ready);
    assert(p.t.start(2));
    p.time.generation = 2;
    assert(p.t.poll(p.time, 8, p.out) == Step::Progress);
    p.negotiate();
    assert(p.t.poll(p.time, 40, p.out) == Step::Progress && get(p.out.tx) == (Peer::AP | 7));
    assert(!p.slave(3).ready && !p.t.up() && !p.t.start(3));
}

static void optionalTimeout() {
    Peer p;
    p.open();
    p.offer();
    for (unsigned cycle = 0; cycle < 2; ++cycle) {
        for (unsigned i = 0; i < Battmgr::Fields; ++i) {
            if (i == Battmgr::Full && cycle) continue;
            p.request(readings[i].op, readings[i].id);
            assert(p.command(Peer::DSP | 14, 73) == Step::Progress);
            if (i == Battmgr::Full) {
                p.time.ms += 2000;
                assert(p.t.poll(p.time, 0, p.out) == Step::Progress && p.out.event == Result::Next);
                assert(!p.out.bytes && p.t.up());
                p.answer(readings[i].op, readings[i].id, 7900000);
                assert(p.input(40) == Step::Progress && p.out.event == Result::Ignored);
                continue;
            }
            p.answer(readings[i].op, readings[i].id, 1);
            assert(p.input(40) == Step::Progress);
        }
        const auto *s = p.t.fresh(p.time);
        assert(s && s->valid == (AllValid & ~(1u << Battmgr::Full)) && !s->has(Battmgr::Full));
        assert(!p.t.refresh(2) && p.t.refresh(1) && !p.t.refresh(1));
    }
    p.request(0x30, 4);
    assert(p.t.fresh(p.time));
    p.time.ms += 2000;
    p.answer(0x30, 4, 99);
    assert(p.input(40) == Step::Reconnect && p.out.event == Result::Reconnect);
    assert(!p.t.fresh(p.time) && !p.t.up());
}

static void intentRequest() {
    Peer p;
    p.open(false);
    assert(p.command(Peer::DSP | 7, 24) == Step::Progress && p.out.bytes == 8);
    assert(get(p.out.tx) == (Peer::AP | 8) && get(p.out.tx + 4) == 0);
    p.answer(0x30, 4, 5);
    assert(p.input(40) == Step::Progress && p.out.event == Result::Ignored);
    assert(get(p.out.tx) == (Peer::AP | 6));
    assert(p.command(Peer::DSP | 7, 1025) == Step::Progress && p.out.bytes == 8);
    assert(get(p.out.tx + 4) == 0);
    assert(p.command(Peer::DSP | 7, 256, 8, 23) == Step::Blocked && !p.out.consumed && !p.out.bytes);
    assert(p.input(8, 24) == Step::Progress && p.out.bytes == 24);
    const uint32_t reply[] = {Peer::AP | 5, 1, 1024, 1, Peer::AP | 8, 1};
    for (unsigned i = 0; i < 6; ++i) assert(get(p.out.tx + 4 * i) == reply[i]);
    assert(p.command(Peer::DSP | 7, 1) == Step::Progress && p.out.bytes == 8 && !get(p.out.tx + 4));
}

static void largeFragments() {
    Peer p;
    p.open();
    p.offer();
    p.request(0x30, 4);
    // A 24-byte first chunk looks like a GET reply but belongs to a
    // 1 KiB PMIC message. Track the chain without retaining the body.
    p.answer(0x30, 4, 8888);
    put(p.wire + 12, 1000);
    assert(p.input(40) == Step::Progress && !p.out.bytes && p.out.event == Result::Ignored);
    put(p.wire + 8, 250);
    for (unsigned left : {750u, 500u, 250u, 0u}) {
        put(p.wire + 12, left);
        assert(p.command(Peer::DSP | 12, 1, 272) == Step::Progress);
        assert(p.out.event == Result::Ignored && p.out.bytes == (left ? 0 : 8));
    }
    assert(get(p.out.tx) == (Peer::AP | 14) && get(p.out.tx + 4) == 1);
    p.answer(0x30, 4, 1234);
    assert(p.input(40) == Step::Progress && p.out.event == Result::Next);
}

static void frameBoundaries() {
    // Every aligned origin and incomplete cut of a data frame. The peer can
    // expose a larger FIFO than the AP's 16 KiB allocation.
    static uint8_t ring[0x8000];
    Peer p;
    p.open();
    p.answer(0x30, 4, 123);
    for (unsigned size : {64u, 80u, 0x4000u, 0x8000u}) {
        for (unsigned at = 0; at < size; at += 8) {
            for (unsigned i = 0; i < 40; ++i) ring[(at + i) % size] = p.wire[i];
            for (unsigned cut = 0; cut <= 40; cut += 8) {
                const auto step = p.t.receive(p.time, {ring, size, at, (at + cut) % size}, 8, p.out);
                if (cut == 40) {
                    assert(step == Step::Progress && p.out.consumed == 40 && p.out.bytes == 8);
                } else {
                    assert(step == (cut ? Step::Partial : Step::Idle));
                    assert(!p.out.consumed && !p.out.bytes);
                }
            }
        }
    }
    put(p.wire + 8, 1025); // Impossible for this channel even with a partial payload.
    assert(p.input(16) == Step::Corrupt && !p.t.up());
}

struct Edge : MappedEdge {
    using MappedEdge::MappedEdge;
    GlinkAdapter link;
    Stamp time{4, 20};
    Result event{};

    Step step() { return link.service(time, event); }
    void push(std::initializer_list<uint32_t> words) {
        assert(!(words.size() & 1));
        for (auto word : words) {
            rx[d[3] / 4] = word;
            d[3] = (d[3] + 4) % RxSize;
            assert(d[3] != d[2]);
        }
    }
    void start() {
        assert(link.bind(time.generation, owner()) && !kicks);
        assert(step() == Step::Idle && !d[1]);
        in[9] = 2;
        assert(step() == Step::Progress && kicks == 1 && bellHead == 8 && !bellTail);
        assert(tx[0] == Peer::AP && tx[1] == 1);
    }
    void get() {
        start();
        push({Peer::AP | 1, 1});
        assert(step() == Step::Progress && kicks == 1);
        push({Peer::DSP | 2, 19, 0, 0, 0, 0, 0, 0});
        std::memcpy(rx + 4, "PMIC_RTR_ADSP_APPS", 19);
        assert(step() == Step::Progress && kicks == 2);
        push({Peer::AP | 4, 0, Peer::DSP | 5, 1, 256, 73});
        assert(step() == Step::Progress && link.up());
        assert(step() == Step::Progress && step() == Step::Progress); // peer and local offers
        assert(step() == Step::Progress && bellHead == 160 && tx[30] == (Peer::AP | 9));
        assert(tx[31] == 73 && tx[34] == 0x800a && tx[36] == 0x30 && tx[38] == 4);
    }
};

static void adapterGates() {
    Edge e(false);
    auto o = e.owner();
    o.doorbell = nullptr;
    assert(!e.link.bind(4, o));
    o = e.owner(); o.owns = nullptr;
    assert(!e.link.bind(4, o));
    o = e.owner(); o.bytes -= 4;
    assert(!e.link.bind(4, o));
    o = e.owner(); o.smem = nullptr;
    assert(!e.link.bind(4, o));
    o = e.owner();
    assert(!e.link.bind(0, o));
    e.revokeAt = 1;
    assert(!e.link.bind(4, o));
    const auto extent = e.part[3];
    e.part[3] = 96 + e.TxSize; // RAM33, mask 0xc
    assert(!e.link.bind(4, o));
    e.part[3] = extent;
    e.part[1] = e.mem[e.Table / 4 + 11] = 3u << 16;
    assert(!e.link.bind(4, o)); // a different remote host
    e.part[1] = e.mem[e.Table / 4 + 11] = 2u << 16;
    e.in[9] = 2; // first high or inherited queue cannot bootstrap
    assert(!e.link.bind(4, o));
    e.in[9] = 0;
    e.d[1] = 8;
    assert(!e.link.bind(4, o) && e.d[1] == 8);
    e.d[1] = 0;
    assert(e.link.bind(4, o) && !e.link.bind(5, o));
    e.in[9] = 2;
    assert(e.step() == Step::Idle && !e.kicks && !e.d[1] && !e.tx[0]);
    e.addRx();
    assert(e.step() == Step::Progress && e.kicks == 1 && e.d[1] == 8);
    assert(e.link.service({3, 21}, e.event) == Step::Stale);
    assert(e.link.service({4, 19}, e.event) == Step::Stale);
    e.link.disconnect(3);
    assert(e.link.bound() && e.step() == Step::Idle);
    e.d[0] = 8;
    e.in[4] = 1;
    assert(e.step() == Step::Reconnect && !e.link.bound() && e.kicks == 1);
    e.in[9] = 0;
    assert(!e.link.bind(5, o)); // A new epoch cannot absorb an unfinished restart.
    e.in[4] = 0;
    assert(!e.link.bind(4, o) && e.link.bind(5, o));
    e.time = {5, 0};
    e.in[9] = 2;
    assert(e.step() == Step::Progress && e.d[1] == 16);
    e.in[9] = 0;
    assert(e.step() == Step::Reconnect && !e.link.bound());
}

static void adapterIdentity() {
    for (unsigned mode = 0; mode < 3; ++mode) {
        Edge e;
        if (!mode) e.item(e.Rx, 513, e.RxSize);
        if (mode == 1) e.in[4] = Smp2p::RestartAck;
        assert(e.link.bind(4, e.owner()) == (mode != 1));
        if (!mode) e.addRx(); // A renamed allocation predates the baseline.
        if (mode == 2) e.in[4] = Smp2p::RestartAck;
        e.in[9] = Smp2p::Ready;
        assert(e.step() == (mode == 1 ? Step::Stale : Step::Reconnect));
        assert(!e.link.bound() && !e.d[1] && !e.d[2] && !e.tx[0] && !e.kicks);
    }
    // Reject an alias both at enrollment and on the final rescan before
    // VERSION. The diagnostic survey alone will find the original first.
    for (unsigned id : {478u, 479u, 480u, 429u, 443u}) {
        for (unsigned mode = 0; mode < 4; ++mode) {
            Edge e;
            const bool late = mode & 1;
            if (late) assert(e.link.bind(4, e.owner()));
            if (mode & 2) {
                auto *header = e.part + e.part[2] / 4 - 8;
                header[0] = (id << 16) | 0xa5a5;
                header[1] = 64;
                header[2] = 0;
                e.part[4] -= 32 + 64;
            } else {
                e.item(e.Part + e.part[3] + 16, id, 64);
                e.part[3] += 16 + 64;
            }
            if (late) {
                e.in[9] = Smp2p::Ready;
                assert(e.step() == Step::Reconnect && e.step() == Step::Stale);
            } else {
                assert(!e.link.bind(4, e.owner()));
            }
            assert(!e.link.bound() && !e.d[1] && !e.d[2] && !e.tx[0] && !e.kicks);
        }
    }
    for (unsigned mode = 0; mode < 6; ++mode) {
        Edge e;
        auto *toc = e.mem + e.Table / 4;
        assert(e.link.bind(4, e.owner()));
        switch (mode) {
        case 0:
            toc[2] = 2;
            std::memcpy(toc + 20, toc + 8, 48);
            break;
        case 1: toc[12] = 64; break;
        case 2: e.in[1] |= 0x4000; break;
        case 3: e.in[3] = 0x1000f; break;
        case 4:
            std::memcpy(e.in + 10, e.in + 5, 20);
            std::memset(e.in + 5, 0, 20);
            e.in[3] = 0x20010; // A low sample in a different slot is not a fresh baseline.
            break;
        case 5:
            e.in[3] = 0x20010; // A neighbor may appear without moving slave-kernel.
            assert(e.step() == Step::Idle && e.link.bound());
            e.in[3] = 0x10010;
            break;
        }
        assert(e.step() == Step::Reconnect && !e.link.bound());
        e.in[mode == 4 ? 14 : 9] = Smp2p::Ready;
        assert(e.step() == Step::Stale && !e.d[1] && !e.d[2] && !e.tx[0] && !e.kicks);
    }
    Edge e;
    auto owner = e.owner();
    owner.smem = reinterpret_cast<volatile uint32_t *>(UINTPTR_MAX - 3);
    assert(!e.link.bind(4, owner) && !e.checks);
}

static void handoffClose() {
    for (unsigned mode = 0; mode < 5; ++mode) {
        Smp2pEdge e;
        GlinkHandoff link;
        auto owner = e.smpOwner();
        owner.doorbell = [](void *ctx, uint32_t client, uint32_t signal) {
            auto *edge = static_cast<Smp2pEdge *>(ctx);
            assert(!edge->held);
            return signal ? Smp2pEdge::bell(ctx, client, signal) : MappedEdge::ring(edge, client, signal);
        };
        GlinkHandoff::Proof proof{4, 1, NX769J_CHARGER_MAGIC, 'a', {}};
        Stamp time{4, 20};
        Result event{};
        auto tick = [&]() { return link.service(time, event); };
        assert(link.bind(4, owner, proof) && tick() == Step::Progress);
        e.addPeer();
        assert(tick() == Step::Idle);
        e.addRx();
        e.in[9] = Smp2p::Ready;
        const uint32_t open[] = {Peer::AP | glink::VersionAck, glink::Reuse, Peer::DSP | glink::Open,
                                 19, 0, 0, 0, 0, 0, 0, Peer::AP | glink::OpenAck, 0};
        std::memcpy(e.rx, open, sizeof(open));
        std::memcpy(e.rx + 4, BatteryTransport::Channel, sizeof(BatteryTransport::Channel));
        e.d[3] = sizeof(open);
        for (unsigned i = 0; i < 3; ++i) assert(tick() == Step::Progress);
        assert(link.up() && e.d[1] == 48 && e.d[2] == sizeof(open));
        auto push = [&](uint32_t cmd, uint32_t value) {
            e.rx[e.d[3] / 4] = Peer::DSP | cmd;
            e.rx[e.d[3] / 4 + 1] = value;
            e.d[3] = (e.d[3] + 8) % e.RxSize;
        };
        if (mode == 4) {
            // Fill TX with rejected oversized requests. A long-lived channel
            // gets its own closing wait if both replies cannot fit yet.
            for (unsigned pos = 48; pos < e.TxSize - 24; pos += 8) {
                push(glink::IntentRequest, 1025);
                assert(tick() == Step::Progress && e.d[1] == pos + 8);
            }
            time.ms += Battmgr::FreshMs;
        }
        const auto head = e.d[1], tail = e.d[2], kicks = e.kicks;
        push(glink::Close, 0);
        if (mode == 1) e.deliver = false;
        if (mode == 2) e.denyAt = e.grants + 6; // Last owner check under the lock.
        if (mode == 3) e.in[9] |= Smp2p::Fatal;
        if (mode == 4) {
            assert(tick() == Step::Blocked && !link.up() && !link.fresh(time));
            assert(e.d[1] == head && e.d[2] == tail && e.kicks == kicks);
            e.d[0] = head;
            ++time.ms;
        }
        assert(tick() == Step::Reconnect && !link.bound() && !e.held && event == Result::Ignored);
        assert(tick() == Step::Stale && !link.refresh(4) && !link.fresh(time) && !link.bind(4, owner, proof));
        if (mode == 2 || mode == 3) {
            assert(e.d[1] == head && e.d[2] == tail && e.kicks == kicks);
        } else {
            assert(e.d[1] == head + 16 && e.d[2] == e.d[3] && e.kicks == kicks + 1);
            assert(e.tx[head / 4] == (Peer::DSP | glink::CloseAck));
            assert(e.tx[head / 4 + 2] == (Peer::AP | glink::Close));
        }
    }
}

static void adapterWrap() {
    Edge e;
    e.d[0] = e.d[1] = e.TxSize - 24;
    e.d[2] = e.d[3] = e.RxSize - 16;
    e.d[4] = 0xabcdef01;
    assert(e.link.bind(4, e.owner()) && e.d[1] == e.TxSize - 24 && e.d[2] == e.RxSize - 16);
    e.in[9] = 2;
    assert(e.step() == Step::Progress && e.bellHead == e.TxSize - 16);
    e.push({Peer::AP | 1, 1});
    assert(e.step() == Step::Progress && e.kicks == 1 && e.d[2] == e.RxSize - 8);
    e.push({Peer::DSP | 2, 19});
    assert(e.step() == Step::Partial && e.d[2] == e.RxSize - 8 && e.kicks == 1);
    e.push({0, 0, 0, 0, 0, 0});
    std::memcpy(e.rx, "PMIC_RTR_ADSP_APPS", 19);
    assert(e.step() == Step::Progress && e.bellHead == 24 && e.bellTail == 24 && e.kicks == 2);
    assert(e.tx[e.TxSize / 4 - 4] == (Peer::DSP | 4) && e.tx[e.TxSize / 4 - 2] == (Peer::AP | 2));
    assert(!std::memcmp(e.tx, "PMIC_RTR_ADSP_APPS", 19));
    e.push({13, 0});
    assert(e.step() == Step::Progress && e.bellTail == 32 && e.bellHead == 24 && e.kicks == 3);
    assert(e.d[0] == e.TxSize - 24 && e.d[3] == 32 && e.d[4] == 0xabcdef01);
    e.push({Peer::DSP | 3, 0});
    assert(e.step() == Step::Reconnect && !e.link.bound() && e.bellTail == 40 && e.bellHead == 40);
    assert(e.tx[6] == (Peer::DSP | 11) && e.tx[8] == (Peer::AP | 3) && e.kicks == 4);
}

static void adapterBackpressure() {
    Edge e;
    e.start();
    for (unsigned at = 8; at < e.TxSize - 24; at += 8) {
        e.push({Peer::AP, 1});
        assert(e.step() == Step::Progress && e.d[1] == at + 8);
    }
    const auto tail = e.d[2], kicks = e.kicks;
    e.push({Peer::AP, 1});
    assert(e.step() == Step::Blocked && e.d[1] == e.TxSize - 24 && e.d[2] == tail && e.kicks == kicks);
    e.d[0] = 8;
    assert(e.step() == Step::Progress && e.d[2] == e.d[3] && e.kicks == kicks + 1);
}

static void adapterLargeRx() {
    Edge e;
    constexpr unsigned size = 0x8000;
    e.item(e.Rx, 480, size);
    e.part[3] = e.Rx + size - e.Part;
    e.d[3] = 8;
    assert(!e.link.bind(4, e.owner()) && !e.d[2] && !e.kicks);
    e.d[2] = e.d[3] = size - 8;
    assert(e.link.bind(4, e.owner()));
    e.in[9] = 2;
    assert(e.step() == Step::Progress);
    // A complete maximum offer wraps. The next command must remain queued
    // until the next service call, even when captured in the same snapshot.
    e.rx[size / 4 - 2] = Peer::DSP | 5;
    e.rx[size / 4 - 1] = 48;
    e.rx[96] = 13;
    e.d[3] = 392;
    assert(e.step() == Step::Progress && e.d[2] == 384 && e.kicks == 1);
    assert(e.step() == Step::Progress && e.bellTail == 392 && e.kicks == 2);
    e.rx[98] = Peer::DSP | 5;
    e.rx[99] = 49;
    e.d[3] += 8;
    assert(e.step() == Step::Corrupt && !e.link.bound() && e.d[2] == 392);
}

static void adapterFailures() {
    for (unsigned mode = 0; mode < 8; ++mode) {
        Edge e;
        e.start();
        e.push({Peer::AP, 1});
        switch (mode) {
        case 0: e.d[1] = 16; break; // foreign AP writer
        case 1: e.d[2] = 8; break;  // foreign AP reader
        case 2: e.d[0] = 16; break; // peer advanced past our head
        case 3: e.d[3] = 7; break;
        case 4: e.in[9] = 10; break;
        case 5: e.revokeAt = e.checks + 2; break; // between decode and publication
        case 6: e.part[3] -= 16 + e.RxSize; break;
        case 7: e.rx[-2] = 8; break; // valid but resized RX item
        }
        const auto head = e.d[1], tail = e.d[2];
        assert(e.step() == Step::Reconnect && !e.link.bound() && !e.link.up());
        assert(e.d[1] == head && e.d[2] == tail && !e.tx[2] && e.kicks == 1);
        assert(e.step() == Step::Stale && !e.link.bind(4, e.owner()));
    }
    {
        Edge e;
        e.start();
        e.push({0xffff, 0});
        assert(e.step() == Step::Corrupt && !e.link.bound() && !e.d[2] && e.kicks == 1);
    }
    {
        Edge e;
        e.get();
        e.deliver = false;
        e.push({Peer::DSP | 9, 1, 24, 0, 0x800a, 1, 0x30, 4, 7900, 0});
        assert(e.step() == Step::Reconnect && !e.link.bound() && e.event == Result::Ignored);
        assert(e.bellHead == 168 && e.d[1] == 168 && e.bellTail == e.d[2] && e.d[2] == e.d[3]);
        assert(e.step() == Step::Stale && !e.link.refresh(4) && !e.link.fresh(e.time));
    }
    {
        Edge e;
        e.get();
        const auto tail = e.d[2];
        e.push({Peer::DSP | 9, 1});
        e.time.ms += Battmgr::TimeoutMs - 1;
        assert(e.step() == Step::Partial && e.link.up());
        ++e.time.ms;
        assert(e.step() == Step::Reconnect && e.event == Result::Reconnect && !e.link.bound());
        assert(e.d[2] == tail && e.d[1] == 160);
    }
}

int main() {
    adapterGates();
    adapterIdentity();
    handoffClose();
    adapterWrap();
    adapterBackpressure();
    adapterLargeRx();
    adapterFailures();
    cycle();
    creditsAndTimeouts();
    wrapAndFragments();
    channelIsolation();
    invalidWire();
    filtersAndReset();
    optionalTimeout();
    intentRequest();
    largeFragments();
    frameBoundaries();
}
