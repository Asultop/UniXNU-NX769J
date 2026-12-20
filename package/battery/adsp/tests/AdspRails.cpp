// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../AdspRails.h"
#include "AdspBandwidthTest.h"
#include <cassert>
#include <cstdio>
#include <type_traits>
#include <vector>

using namespace nx769j_power;
using Result = AdspRailResult;
namespace {
constexpr Resource cx{0x30030, 8, {0, 16, 56, 64, 128, 192, 256, 384}};
constexpr Resource mx{0x30040, 5, {0, 16, 192, 256, 384}};
constexpr Resource xo{0x300d0, 4, {0, 32, 80, 128}};
constexpr AdspVotes full{7, 4, 3}, base{2, 1, 1};
bool same(AdspVotes a, AdspVotes b) { return a.cx == b.cx && a.mx == b.mx && a.xo == b.xo; }

// Independent byte offsets from the v3 register table. No other addresses
// are legal, including the v2 response register and every sibling command.
enum Reg : unsigned {
    Id = 0, IrqEn = 0xd00, Irq = 0xd04, Clear = 0xd08, Idle0 = 0xd28, En0 = 0xd2c,
    Wait = 0xfc0, Ctl = 0xfc4, Idle = 0xfc8, En = 0xfcc, Msg = 0xfd4, Addr = 0xfd8,
    Data = 0xfdc, Status = 0xfe0, Resp = 0xfe4, Idle2 = 0x1268, En2 = 0x126c
};
constexpr uint32_t mode = 0x10000, trigger = 0x1010000, readMsg = 0x108, writeMsg = 0x10108;
struct Transfer { uint32_t msg, addr, value; };
struct Bus;
using Rails = AdspRails<Bus>;
static_assert(!std::is_copy_constructible<Rails>::value && !std::is_copy_assignable<Rails>::value);

struct Bus {
    uint32_t reg[0x1300 / 4]{};
    AdspVotes live = base, injected{};
    bool granted = true, leased = false, lost = false, readOnly = false, generic = false;
    unsigned acquires = 0, releases = 0, reads = 0, writes = 0, delays = 0, acks = 0, responses = 0;
    unsigned stall = 0, finishAfter = 0, loseAt = 0, loseRead = 0, loseDelay = 0;
    unsigned flipAt = 0;
    unsigned dropAt = 0, addIrqAt = 0, badAt = 0;
    uint32_t badStatus = 0;
    unsigned touch = 0x41600;
    unsigned touchAddress() const { assert(owned()); return touch; }
    Rails *reenter = nullptr;
    std::vector<Transfer> history;
    uint32_t &operator[](unsigned off) { assert(off % 4 == 0 && off < sizeof(reg)); return reg[off / 4]; }
    Bus() {
        auto &r = *this;
        r[Id] = 0x30200;
        r[Idle0] = r[Idle] = r[Idle2] = 1;
        r[IrqEn] = 0x81;
        r[Irq] = 0x80;
        r[Ctl] = mode;
        r[Wait] = 0x124;
        r[Msg] = 0x10008;
        r[Addr] = 0x41234;
        r[Data] = 0xabcd;
        r[Status] = 0x10101; // Stale success alone must never retire a command.
        r[Resp] = 0x55;
    }
    void restored(uint32_t irqEn = 0x81) {
        auto &r = *this;
        assert(r[IrqEn] == irqEn && r[Irq] == 0x80 && r[Ctl] == mode && r[Wait] == 0x124);
        assert(r[Idle] == 1 && !r[En] && r[Msg] == 0x10008 && r[Addr] == 0x41234 && r[Data] == 0xabcd);
        assert(acks == history.size());
    }
    bool acquire(AdspVotes &prior) {
        assert(!leased && same(prior, {}));
        ++acquires;
        if (!granted) return false;
        leased = true;
        prior = injected;
        return true;
    }
    unsigned approvals = 0, denyAt = 0;
    bool canRaise() { assert(owned()); return ++approvals != denyAt; }
    bool owned() const { return leased && !lost; }
    void release() { assert(owned()); leased = false; ++releases; }
    uint32_t &value(uint32_t address) {
        if (address == cx.address) return live.cx;
        if (address == mx.address) return live.mx;
        assert(address == xo.address);
        return live.xo;
    }
    void complete() {
        auto &r = *this;
        assert(!history.empty() && r[Ctl] == trigger && r[En] == 1);
        const Transfer &t = history.back();
        if (!generic && (t.addr >> 16) == 4) {
            constexpr uint32_t expected[] = {3200, 1, 7};
            assert(readOnly && t.msg == readMsg && t.addr == touch + 4 * (history.size() - 1));
            assert(history.size() <= 3);
            r[Resp] = expected[history.size() - 1] ^ unsigned(flipAt == history.size());
        } else if (generic) {
            assert(t.msg == readMsg && readOnly);
            r[Resp] = (t.addr ^ 0x51510000u) ^ unsigned(flipAt == history.size());
        } else if ((t.addr >> 16) == 5) {
            assert(t.msg == readMsg && readOnly);
            r[Resp] = (0x60000000u | t.addr) ^ unsigned(flipAt == history.size());
        } else if (t.msg == readMsg) r[Resp] = value(t.addr) ^ unsigned(flipAt == history.size());
        else value(t.addr) = t.value;
        r[Idle] = 1;
        r[Status] = history.size() == badAt ? badStatus : (history.size() % 2 ? 0x10100 : 0x10101);
        r[Irq] |= 2;
        if (history.size() == addIrqAt) r[IrqEn] |= 0x40;
    }
    void delay(unsigned us) {
        assert(owned() && us == 10);
        ++delays;
        if (delays == finishAfter) complete();
        if (delays == loseDelay) lost = true;
    }
    uint32_t read(unsigned off) {
        assert(owned());
        auto &r = *this;
        switch (off) {
        case Resp:
            assert((r[Irq] & 2) && r[Idle] == 1 && r[En] == 1 && (r[Status] & ~1u) == 0x10100);
            assert(r[Msg] == readMsg && r[Ctl] == trigger);
            ++responses;
            break;
        case Data: assert(!readOnly); break;
        case Id: case IrqEn: case Irq: case Idle0: case En0: case Idle2: case En2:
        case Wait: case Ctl: case Idle: case En: case Msg: case Addr: case Status: break;
        default: assert(false);
        }
        if (++reads == loseRead) lost = true;
        return r[off];
    }
    void write(unsigned off, uint32_t v) {
        assert(owned());
        auto &r = *this;
        ++writes;
        if (writes == dropAt) return;
        switch (off) {
        case IrqEn: assert(!((r[IrqEn] ^ v) & ~2u)); break;
        case Clear:
            assert(v == 2 && (r[Irq] & 2) && r[Idle] == 1 && !r[En] && !r[Wait]);
            r[Irq] &= ~2u;
            ++acks;
            break;
        case Data: assert(!readOnly); break;
        case Ctl: assert(!v || v == mode || (v == trigger && r[Ctl] == mode)); break;
        case Msg: case Addr: case Wait: case En: break;
        default: assert(false);
        }
        if (off != Clear) r[off] = v;
        if (off == Ctl && v == trigger) {
            assert(r[Idle] == 1 && !(r[Irq] & 7) && (r[IrqEn] & 2) && r[En] == 1);
            assert(r[Wait] == (!generic && (r[Addr] >> 16) == 4 ? 0u : 1u));
            assert(r[Msg] == readMsg || (!readOnly && r[Msg] == writeMsg));
            history.push_back({r[Msg], r[Addr], r[Data]});
            r[Idle] = 0;
            if (reenter) {
                AdspVotes out = full;
                assert(reenter->activate(cx, mx, xo) == Result::Busy);
                assert(reenter->snapshot(out) == Result::Busy && same(out, {}));
                assert(reenter->rollback() == Result::Busy);
            }
            if (history.size() != stall) complete();
        }
        if (writes == loseAt) lost = true;
    }
    void check(unsigned i, unsigned message, const Resource &res, unsigned data = 0xabcd) {
        assert(i < history.size());
        const Transfer &t = history[i];
        assert(t.msg == message && t.addr == res.address && t.value == data);
    }
    void checkReads(unsigned i = 0) {
        check(i, readMsg, cx);
        check(i + 1, readMsg, mx);
        check(i + 2, readMsg, xo);
    }
};

void touchReadback() {
    // A missed wait-mask change may not submit even the first read.
    {
        Bus b;
        b.readOnly = true;
        b.dropAt = 4; // Control, message, address, wait
        Rails rails(b);
        Rails::TouchCheck c{};
        assert(rails.touchControl(c) == Result::VerifyFailed && !rails.held());
        assert(!c.completed && !c.matches && b.history.empty());
        b.restored();
    }
    for (unsigned address : {0u, 0x41604u, 0x41600u}) for (unsigned flip = 0; flip <= 3; ++flip) {
        Bus b;
        b.readOnly = true;
        b.touch = address;
        b.flipAt = flip;
        Rails rails(b);
        Rails::TouchCheck c{};
        const auto rc = rails.touchControl(c);
        assert(!rails.held() && b.releases == 1);
        if (address != 0x41600) assert(rc == Result::Unknown && !c.completed && !b.writes);
        else {
            assert(c.completed == 3 && b.responses == 3);
            assert(c.matches == (flip ? 7u ^ (1u << (flip - 1)) : 7u));
            assert(rc == (flip ? Result::VerifyFailed : Result::Ok));
        }
        b.restored();
    }
    Bus b;
    b.stall = 2;
    b.readOnly = true;
    Rails rails(b);
    Rails::TouchCheck c{};
    assert(rails.touchControl(c) == Result::TimedOut && rails.held());
    assert(c.completed == 1 && c.matches == 1 && c.raw[1] == ~0u);
    b.complete();
    assert(rails.rollback() == Result::Ok && !rails.held() && b.history.size() == 2);
    b.restored();
}

void measuredCycle() {
    for (unsigned flip : {0u, 7u, 8u, 9u, 13u, 14u, 15u}) {
        Bus b;
        Rails rails(b);
        b.reenter = &rails;
        b.flipAt = flip;
        Rails::Audit a{};
        const auto rc = rails.exercise(cx, mx, xo, a);
        assert((rc == Result::Ok) == !flip);
        assert(same(a.before, base) && same(b.live, base));
        assert(b.acquires == 1 && b.releases == 1 && !rails.held());
        assert((a.release == Result::Ok) == (flip < 13));
        if (!flip) {
            assert(same(a.active, full) && same(a.after, base));
            b.checkReads(); b.checkReads(6); b.checkReads(12);
            assert(b.history.size() == 15 && b.responses == 9);
        }
        b.restored();
    }
    Bus model;
    Rails ref(model);
    Rails::Audit reference{};
    assert(ref.exercise(cx, mx, xo, reference) == Result::Ok);
    for (unsigned i = 1; i <= model.reads + model.writes; ++i) {
        Bus b;
        if (i <= model.reads) b.loseRead = i;
        else b.loseAt = i - model.reads;
        Rails rails(b);
        Rails::Audit a{};
        assert(rails.exercise(cx, mx, xo, a) == Result::Lost && rails.held() && !b.releases);
        const unsigned activity = b.reads + b.writes;
        b.lost = false;
        assert(rails.rollback() == Result::Lost && b.reads + b.writes == activity);
    }
    for (unsigned stall : {7u, 8u, 9u, 13u, 14u, 15u}) {
        Bus b;
        Rails rails(b);
        b.stall = stall;
        Rails::Audit a{};
        assert(rails.exercise(cx, mx, xo, a) != Result::Ok && rails.held());
        assert(b.history.size() == stall && !b.releases && same(a.after, {}));
        b.complete();
        assert(rails.rollback() == Result::Ok && !rails.held() && same(b.live, base));
        assert(b.history.size() == stall + (stall < 10 ? 3 : 0));
        b.restored();
    }
    Bus b;
    Rails rails(b);
    Rails::Audit a{};
    assert(rails.activate(cx, mx, xo) == Result::Ok);
    assert(rails.exercise(cx, mx, xo, a) == Result::Busy && rails.held() && same(b.live, full));
    assert(rails.rollback() == Result::Ok);
    b.denyAt = b.approvals + 2;
    assert(rails.exercise(cx, mx, xo, a) == Result::SupplyLost && !rails.held());
    assert(same(b.live, base) && same(a.active, {}) && same(a.after, {}));
    b.restored();
}

void supplyLoss() {
    for (unsigned refused = 1; refused <= 3; ++refused) {
        Bus b;
        b.denyAt = refused;
        Rails rails(b);
        assert(rails.activate(cx, mx, xo) == Result::SupplyLost);
        assert(b.approvals == refused && b.releases == 1 && !rails.held());
        assert(b.history.size() == 3 + 2 * (refused - 1));
        b.checkReads();
        if (refused >= 2) {
            b.check(3, writeMsg, xo, 3);
            b.check(b.history.size() - 1, writeMsg, xo, base.xo);
        }
        if (refused == 3) {
            b.check(4, writeMsg, cx, 7);
            b.check(5, writeMsg, cx, base.cx);
        }
        b.restored();
        assert(same(b.live, base) && rails.rollback() == Result::Ok);
    }
}

void allPriors() {
    for (unsigned c = 0; c < 8; ++c) for (unsigned m = 0; m < 5; ++m) for (unsigned x = 0; x < 4; ++x) {
        for (bool inject : {false, true}) {
            Bus b;
            const AdspVotes prior{c, m, x};
            b.live = prior;
            if (inject) b.injected = prior;
            Rails rails(b);
            assert(rails.activate(cx, mx, xo) == Result::Ok && rails.held() && b.owned());
            assert(same(b.live, full) && b.acquires == 1 && !b.releases);
            b.restored();
            assert(rails.activate(cx, mx, xo) == Result::Busy);
            AdspVotes out = full;
            assert(rails.snapshot(out) == Result::Busy && same(out, {}));
            unsigned i = 0;
            if (!inject) { b.checkReads(); i = 3; }
            assert(b.responses == i);
            if (x != 3) b.check(i++, writeMsg, xo, 3);
            if (c != 7) b.check(i++, writeMsg, cx, 7);
            if (m != 4) b.check(i++, writeMsg, mx, 4);
            assert(b.history.size() == i);
            assert(rails.rollback() == Result::Ok && !rails.held() && !b.leased);
            assert(rails.rollback() == Result::Ok && b.releases == 1 && b.acquires == 1);
            if (m != 4) b.check(i++, writeMsg, mx, m);
            if (c != 7) b.check(i++, writeMsg, cx, c);
            if (x != 3) b.check(i++, writeMsg, xo, x);
            assert(b.history.size() == i && same(b.live, prior));
            b.restored();
        }
    }
}

void snapshotAndRefresh() {
    Bus b;
    Rails rails(b);
    b.readOnly = true;
    b.reenter = &rails;
    b.injected = full; // snapshot always issues real reads.
    b[IrqEn] |= 2;
    b.addIrqAt = 2;
    b.stall = 1;
    b.finishAfter = 3;
    AdspVotes out{};
    assert(rails.snapshot(out) == Result::Ok && same(out, base) && same(b.live, base));
    assert(!rails.held() && !b.leased && b.acquires == 1 && b.releases == 1);
    assert(b.delays == 3 && b.responses == 3 && b.history.size() == 3);
    b.checkReads();
    b.restored(0xc3);
    b.injected = {};
    b.readOnly = false;
    b.live = {4, 4, 2};
    assert(rails.activate(cx, mx, xo) == Result::Ok && b.acquires == 2 && b.releases == 1);
    b.checkReads(3);
    b.check(6, writeMsg, xo, 3);
    b.check(7, writeMsg, cx, 7);
    assert(rails.rollback() == Result::Ok && !rails.held());
    b.check(8, writeMsg, cx, 4);
    b.check(9, writeMsg, xo, 2);
    assert(b.history.size() == 10 && same(b.live, {4, 4, 2}));
    b.restored(0xc3);
}

void bandwidth() {
    // Independent values in AOP record order. LP0 and CE0 occur after the
    // shared branches in CMD-DB, and come first in the transmitted survey.
    constexpr unsigned sequence[] = {0x50050, 0x50034, 0x5001c, 0x50010, 0x50008, 0x50004, 0x50000, 0x50068};
    constexpr uint32_t names[] = {0x30434d, 0x304853, 0x314853, 0x304e53, 0x334e53, 0x304543, 0x30504c, 0x564341};
    constexpr unsigned addr[] = {0, 4, 8, 16, 28, 52, 80, 104};
    constexpr unsigned unit[] = {4200000, 4200000, 4200000, 530000, 530000, 7935, 2400000, 1};
    constexpr unsigned geom[] = {16, 0x10040, 0x10040, 0x30010, 0x30008, 0x60008, 0xa0040, 0xc0000};
    static uint32_t words[CmdDbSize / 4]{};
    words[1] = 0x0c0330db;
    words[2] = 5;
    words[3] = (8u << 16) | 192;
    auto row = words + 144 / 4;
    auto data = row + 48;
    for (unsigned i = 0; i < 8; ++i) {
        row[6*i] = names[i];
        row[6*i+4] = 0x50000 + addr[i];
        row[6*i+5] = (i << 19) | 8;
        data[2*i] = unit[i];
        data[2*i+1] = geom[i];
    }
    bcm_test::run(words);
    AdspBandwidth sample{};
    for (unsigned flip = 8; flip <= 16; ++flip) {
        Bus b;
        Rails rails(b);
        b.readOnly = true;
        b.flipAt = flip == 8 ? 0 : flip;
        CmdDb db{words, 0};
        assert(rails.bandwidth(db, sample) == (flip == 8 ? Result::Ok : Result::Unknown));
        assert(sample.matched == 8 && sample.completed == 16 && sample.changed == (flip == 8 ? 0 : 1u << (flip-9)));
        assert(!rails.held() && b.acquires == 1 && b.releases == 1 && b.responses == 16 && b.history.size() == 16);
        for (unsigned j = 0; j < 16; ++j) {
            const unsigned a = sequence[j % 8];
            assert(b.history[j].msg == readMsg && b.history[j].addr == a);
            const auto pair = sample.raw[j % 8];
            assert((j < 8 ? pair.first : pair.second) == ((0x60000000u | a) ^ unsigned(j+1 == b.flipAt)));
        }
        b.restored();
    }
    for (unsigned i = 1; i <= 16; ++i) {
        Bus b;
        Rails rails(b);
        b.readOnly = true;
        b.stall = i;
        CmdDb db{words, 0};
        assert(rails.bandwidth(db, sample) == Result::TimedOut && rails.held() && sample.completed == i-1);
        assert(b.history.size() == i && b.acks == i-1 && !b.releases);
        b.complete();
        assert(rails.rollback() == Result::Ok && b.acks == i && b.releases == 1);
        b.restored();
    }
    Bus b;
    Rails rails(b);
    for (auto at : {row, row+4, row+5, data, data+1, data+15, row+47}) {
        *at ^= 1;
        CmdDb db{words, 0};
        assert(rails.bandwidth(db, sample) == Result::Invalid && !b.acquires && !sample.completed);
        *at ^= 1;
    }
    data[1] |= 1u << 24;
    CmdDb db{words, 0};
    assert(rails.bandwidth(db, sample) == Result::Invalid && !b.acquires);
    data[1] &= 0xffffff;
    row[6] = row[0];
    assert(rails.bandwidth(db, sample) == Result::Invalid && !b.acquires);
    row[6] = names[1];
    db.reads = 8192;
    assert(rails.bandwidth(db, sample) == Result::Invalid && !b.acquires);
}

void guards() {
    Bus b;
    Rails rails(b);
    Resource wrong = cx;
    ++wrong.levels[2];
    assert(rails.activate(wrong, mx, xo) == Result::Invalid);
    wrong = mx; wrong.address = cx.address;
    assert(rails.activate(cx, wrong, xo) == Result::Invalid);
    wrong = xo; wrong.count = 17;
    assert(rails.activate(cx, mx, wrong) == Result::Invalid && !b.acquires);
    b.granted = false;
    AdspVotes out = base;
    assert(rails.snapshot(out) == Result::Busy && same(out, {}));
    assert(rails.activate(cx, mx, xo) == Result::Busy && !rails.held() && !b.releases);
    b.granted = true;
    for (AdspVotes invalid : {AdspVotes{1, 2, ~0u}, AdspVotes{8, 0, 0}, AdspVotes{1, 5, 2}, AdspVotes{2, 4, 4}}) {
        b.injected = invalid;
        assert(rails.activate(cx, mx, xo) == Result::Unknown && !b.leased && !rails.held());
    }
    assert(!b.reads && !b.writes);
    b.injected = {};
    for (uint32_t id : {0u, 0x20000u, 0x30100u, ~0u}) {
        b[Id] = id;
        assert(rails.snapshot(out) == Result::Invalid && !rails.held() && !b.writes);
    }
    b[Id] = 0x30200;
    for (unsigned off : {Idle0, Idle, Idle2, En0, En, En2, Ctl, Irq, IrqEn, Wait, Addr, Msg}) {
        uint32_t old = b[off];
        b[off] = off == Ctl ? trigger : ~0u;
        assert(rails.snapshot(out) == Result::Busy && !rails.held() && !b.writes);
        b[off] = old;
    }
    for (uint32_t pending : {1u, 2u, 4u}) {
        b[Irq] = pending;
        assert(rails.activate(cx, mx, xo) == Result::Busy && !rails.held() && !b.writes);
    }
    for (bool snap : {true, false}) for (unsigned i = 1; i <= 3; ++i) {
        Bus invalid;
        invalid.readOnly = true;
        if (i == 1) invalid.live.cx = 8;
        if (i == 2) invalid.live.mx = 0x104;
        if (i == 3) invalid.live.xo = ~0u;
        Rails r(invalid);
        out = {};
        assert((snap ? r.snapshot(out) : r.activate(cx, mx, xo)) == Result::Unknown);
        assert(same(out, {}) && !r.held() && invalid.releases == 1 && invalid.responses == i);
        invalid.restored();
    }
}

void delayedCommands() {
    // Every command can finish late, including a restore. Drain it once and
    // unwind only the raises actually triggered before the timeout.
    for (unsigned nth = 1; nth <= 9; ++nth) {
        Bus b;
        Rails rails(b);
        b.stall = nth;
        b.readOnly = nth <= 3;
        Result rc = rails.activate(cx, mx, xo);
        if (nth > 6) {
            assert(rc == Result::Ok && same(b.live, full));
            rc = rails.rollback();
        }
        assert(rc == Result::TimedOut && b.delays == Rails::MaxPolls - 1);
        assert(b.history.size() == nth && b.acks == nth - 1 && b[Ctl] == trigger && b[En] == 1);
        assert(rails.held() && b.owned() && !b.releases);
        const unsigned writes = b.writes;
        assert(rails.rollback() == Result::TimedOut && b.writes == writes);
        assert(rails.activate(cx, mx, xo) == Result::Busy && b.writes == writes);
        b.complete();
        assert(rails.rollback() == Result::Ok && !rails.held() && b.releases == 1);
        const unsigned count = nth <= 3 ? nth : nth <= 6 ? 3 + (nth - 3) * 2 : 9;
        assert(b.history.size() == count && same(b.live, base));
        b.restored();
    }
    for (uint32_t bad : {0u, 1u, 0x101u, 0x10000u, 0x10102u, ~0u}) {
        Bus b;
        b.readOnly = true;
        b.badAt = 2;
        b.badStatus = bad;
        Rails rails(b);
        AdspVotes sample = full;
        assert(rails.snapshot(sample) == Result::Incomplete && same(sample, {}));
        assert(rails.held() && b.acks == 1 && b.responses == 1 && b.delays == Rails::MaxPolls - 1);
        b[Status] = 0x10101;
        assert(rails.rollback() == Result::Ok && !rails.held() && same(sample, {}));
        assert(b.acks == 2 && b.responses == 2 && b.history.size() == 2);
        b.restored();
    }
    Bus b;
    b.stall = 1;
    b.readOnly = true;
    Rails rails(b);
    AdspVotes out = full;
    assert(rails.snapshot(out) == Result::TimedOut && same(out, {}) && !b.responses);
    b[Idle] = 1; // Stale CMD_STATUS, no fresh IRQ.
    const unsigned writes = b.writes;
    assert(rails.rollback() == Result::TimedOut && b.writes == writes && !b.responses);
    b[Idle] = 0; b[Irq] |= 2;
    assert(rails.rollback() == Result::TimedOut && b.writes == writes && !b.responses);
    b.complete();
    b[Addr] = mx.address;
    assert(rails.rollback() == Result::VerifyFailed && b.writes == writes && !b.responses);
    b[Addr] = cx.address;
    assert(rails.rollback() == Result::Ok && b.responses == 1 && !rails.held());
    b.restored();
}

void cleanupFailures() {
    // Dropped setup writes must not be mistaken for issued votes.
    for (bool reading : {false, true}) {
        const unsigned setup = reading ? 7 : 8;
        for (unsigned n = 1; n <= setup; ++n) {
            Bus b;
            Rails rails(b);
            b.readOnly = reading;
            b.dropAt = n;
            if (!reading) b.injected = base;
            assert(rails.activate(cx, mx, xo) == Result::VerifyFailed && !rails.held());
            assert(b.history.empty() && same(b.live, base) && b.releases == 1);
            b.restored();
        }
    }
    Bus b;
    b.injected = base;
    Rails rails(b);
    assert(rails.activate(cx, mx, xo) == Result::Ok);
    const unsigned perWrite = b.writes / 3;
    assert(rails.rollback() == Result::Ok);
    b.history.clear(); b.acks = 0;
    b.dropAt = b.writes + perWrite + 3; // CX setup after XO raised.
    assert(rails.activate(cx, mx, xo) == Result::VerifyFailed && !rails.held());
    assert(b.history.size() == 2 && same(b.live, base));
    b.check(0, writeMsg, xo, 3); b.check(1, writeMsg, xo, 1);
    b.restored();
    for (unsigned n : {3u, 10u, 12u, 15u, 16u, 17u, 18u, 19u, 20u}) {
        Bus t;
        Rails r(t);
        t.injected = base;
        assert(r.activate(cx, mx, xo) == Result::Ok);
        t.dropAt = t.writes + n;
        assert(r.rollback() == Result::VerifyFailed && t.leased && r.held());
        if (n == 3) t.restored();
        assert(r.rollback() == Result::Ok && !t.leased && same(t.live, base));
        assert(t.history.size() == 6);
        t.restored();
    }
    Bus conflict;
    Rails c(conflict);
    conflict.injected = base;
    assert(c.activate(cx, mx, xo) == Result::Ok);
    conflict[En0] = 1;
    const unsigned raised = conflict.writes;
    assert(c.rollback() == Result::Busy && conflict.writes == raised && c.held());
    conflict[En0] = 0;
    conflict.dropAt = raised + 14; // Lost W1C. Do not acknowledge a second time.
    assert(c.rollback() == Result::VerifyFailed && c.held());
    const unsigned cleared = conflict.writes;
    assert(c.rollback() == Result::VerifyFailed && conflict.writes == cleared);
    conflict[Irq] &= ~2u; // The previously issued W1C finally takes effect.
    ++conflict.acks;
    conflict[Addr] = 0xdec0;
    assert(c.rollback() == Result::VerifyFailed && conflict.writes == cleared);
    conflict[Addr] = mx.address;
    assert(c.rollback() == Result::Ok && same(conflict.live, base));
    assert(conflict.history.size() == 6);
    conflict.restored();
}

void readOnlyValues() {
    Bus b;
    b.generic = b.readOnly = true;
    Rails rails(b);
    uint32_t addresses[16] = {};
    uint32_t values[16] = {};
    for (unsigned i = 0; i < 8; ++i) {
        addresses[2 * i] = 0x4a000 + 0x100 * i;
        addresses[2 * i + 1] = addresses[2 * i] + 4;
    }
    assert(rails.readOnlyValues(addresses, values, 16) == Result::Ok);
    assert(!rails.held() && !b.leased && b.history.size() == 16);
    for (unsigned i = 0; i < 16; ++i) assert(values[i] == (addresses[i] ^ 0x51510000u));
    b.restored();
    uint32_t repeat[16] = {};
    assert(rails.readOnlyValues(addresses, values, 16, repeat) == Result::Ok);
    assert(!rails.held() && !b.leased && b.acquires == 2 && b.releases == 2 && b.history.size() == 48);
    for (unsigned i = 0; i < 16; ++i) assert(values[i] == repeat[i]);
    b.restored();
    const unsigned acquires = b.acquires, writes = b.writes, reads = b.reads;
    assert(rails.readOnlyValues(addresses, values, 16, values) == Result::Invalid);
    assert(rails.readOnlyValues(addresses, values, 0) == Result::Invalid);
    assert(rails.readOnlyValues(nullptr, values, 1) == Result::Invalid);
    uint32_t bad[2] = {0x4a000, 0x4a001};
    assert(rails.readOnlyValues(bad, values, 2) == Result::Invalid);
    bad[1] = bad[0];
    assert(rails.readOnlyValues(bad, values, 2) == Result::Invalid);
    assert(acquires == b.acquires && writes == b.writes && reads == b.reads && !rails.held());
}

void ownershipLoss() {
    // Revoke at every bus access in an ordinary read/raise/restore sequence.
    Bus reference;
    Rails run(reference);
    assert(run.activate(cx, mx, xo) == Result::Ok && run.rollback() == Result::Ok);
    for (unsigned kind = 0; kind < 3; ++kind) {
        const unsigned count = kind == 0 ? reference.reads : kind == 1 ? reference.writes : 1;
        for (unsigned i = 1; i <= count; ++i) {
            Bus b;
            Rails rails(b);
            if (kind == 0) b.loseRead = i;
            if (kind == 1) b.loseAt = i;
            if (kind == 2) { b.stall = 1; b.loseDelay = i; }
            Result rc = rails.activate(cx, mx, xo);
            if (rc == Result::Ok) rc = rails.rollback();
            assert(rc == Result::Lost && rails.held() && !b.releases);
            const unsigned reads = b.reads, writes = b.writes;
            b.lost = false; // A later grant cannot restore continuity.
            assert(rails.rollback() == Result::Lost && rails.held());
            assert(b.reads == reads && b.writes == writes && !b.releases);
        }
    }
    std::printf("AdspRails: %u read, %u write and 1 delay revocation points passed\n", reference.reads, reference.writes);
}
} // namespace

int main() {
    touchReadback();
    measuredCycle();
    allPriors();
    supplyLoss();
    snapshotAndRefresh();
    bandwidth();
    guards();
    delayedCommands();
    cleanupFailures();
    readOnlyValues();
    ownershipLoss();
    std::puts("AdspRails: 160 hardware-model + 160 injected baselines, guards and recovery passed");
}
