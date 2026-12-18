// SPDX-License-Identifier: BSD-2-Clause-Patent
// Independent apps DRV2 register model. No access to hardware.
#include "../storage/Nx769jMpssTcs.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <initializer_list>
#include <vector>

namespace {
using namespace nx_mpss;
constexpr unsigned Irq = 0xd00, Pending = 0xd04, Clear = 0xd08;
constexpr unsigned Wait = 0xfc0, Control = 0xfc4, Idle = 0xfc8, Enable = 0xfcc, Msg = 0xfd4;
constexpr unsigned Mode = 0x10000, Fire = 0x1010000, Commit = 0x40000000, Valid = 0x20000000;
enum Fault { Good, Late, Drift, NoIrq, LostIrq, Sibling, Partial, StatusError, BusyIdle,
             AlterWord, AlterMask, NoClear, Reset, Revoke };
unsigned cases;

struct Bus {
    const TcsWord *words;
    unsigned count;
    Fault fault;
    unsigned regs[0x2000 / 4]{}, original[0x2000 / 4]{};
    unsigned writes = 0, delays = 0, triggers = 0, clears = 0, samples = 0, revokeAt;
    bool live = true;
    unsigned &at(unsigned offset) {
        assert(!(offset & 3) && offset < sizeof(regs));
        return regs[offset / 4];
    }
    Bus(const TcsWord *w, unsigned n, Fault f = Good, unsigned revoke = 0) :
        words(w), count(n), fault(f), revokeAt(revoke) {
        ++cases;
        at(0) = 0x30200;
        at(Irq) = (cases & 1) ? 0x80000005u : 0x80000007u;
        at(Pending) = 0x100;
        at(Wait) = 0xa500;
        at(Control) = (cases & 2) ? Mode : 0;
        for (unsigned i = 0; i < 3; ++i) at(0xd28 + 672 * i) = 1;
        for (unsigned i = 0; i < 16; ++i) {
            at(Msg + 24 * i) = 0x108;
            at(Msg + 24 * i + 4) = 0x41230 + 4 * i;
            at(Msg + 24 * i + 8) = 0x1230 + i;
            at(Msg + 24 * i + 12) = 0x10101; // stale success cannot replace a new IRQ
        }
        memcpy(original, regs, sizeof(regs));
    }
    bool owned() const { return live; }
    unsigned read(unsigned offset) {
        assert(live);
        if (fault == Drift && offset == Msg + 4 && ++samples == 2) return 9;
        return at(offset);
    }
    void delay(unsigned us) {
        assert(live && us == 10 && triggers == 1 && !clears);
        if (++delays == 3 && fault == Late) {
            at(Pending) |= 2;
            at(Idle) = 1;
        }
    }
    void start() {
        assert(!triggers++ && at(Control) == Mode && at(Enable) == (1u << count) - 1);
        assert(at(Irq) == (original[Irq / 4] | 2) && at(Pending) == 0x100);
        unsigned wait = 0;
        for (unsigned i = 0; i < count; ++i) {
            unsigned atCmd = Msg + 24 * i;
            assert(at(atCmd) == (words[i].wait ? 0x10108u : 0x10008u));
            assert(at(atCmd + 4) == words[i].address && at(atCmd + 8) == words[i].data);
            wait |= words[i].wait << i;
            at(atCmd + 12) = 0x10100 | (i & 1);
        }
        assert(at(Wait) == wait);
        if (fault != NoIrq && fault != Late) at(Pending) |= 2;
        if (fault == Sibling) at(Pending) |= 4;
        if (fault == Partial) at(Msg + 12 + 24 * (count - 1)) = 0x100;
        if (fault == StatusError) at(Msg + 12) = 0x10102;
        if (fault == BusyIdle || fault == Late) at(Idle) = 0;
        if (fault == AlterWord) at(Msg + 8) ^= 1;
        if (fault == AlterMask) at(Irq) ^= 1;
        if (fault == Reset) at(0) = 0;
    }
    void write(unsigned offset, unsigned value) {
        assert(live);
        ++writes;
        if (offset == Clear) {
            assert(triggers == 1 && !clears++ && value == 2 && at(Pending) == 0x102);
            assert(!at(Control) && !at(Enable) && !at(Wait));
            if (fault != NoClear) at(Pending) &= ~2u;
        } else {
            assert(offset == Control || offset == Enable || offset == Wait || offset == Irq ||
                   (offset >= Msg && offset < Msg + count * 24 && (offset - Msg) % 24 <= 8));
            if (offset == Irq) assert(!((value ^ original[Irq / 4]) & ~2u));
            if (offset == Control && value == Fire) start();
            if (fault == LostIrq && offset == Control && value == Mode && triggers) at(Pending) &= ~2u;
            at(offset) = value;
        }
        if (writes == revokeAt) live = false;
    }
    void verify() {
        assert(triggers == 1 && clears == 1 && live && delays == (fault == Late ? 3u : 0u));
        for (unsigned i = 0; i < sizeof(regs); i += 4) {
            if (i >= Msg && i < Msg + count * 24 && (i - Msg) % 24 == 12) continue;
            assert(at(i) == original[i / 4]);
        }
    }
};

void reject(const TcsWord *w, unsigned n) {
    Bus bus(w, n);
    assert(issueTcs(bus, w, n) == TcsResult::Busy && !bus.writes);
}
unsigned run(const TcsWord *w, unsigned n, Fault f = Good) {
    Bus bus(w, n, f);
    assert(issueTcs(bus, w, n) == TcsResult::Done);
    bus.verify();
    return bus.writes;
}
} // namespace

int main() {
    const unsigned addresses[] = {0x50000,0x50008,0x50004,0x5001c,0x50010,0x50034,0x50068};
    const unsigned votes[] = {0x2fffffff,0x20000001,0x20004001,0,0x20004001,0x2fffffff,0x20000003};
    const unsigned vcd[] = {0,1,1,3,3,6,12};
    TcsWord words[8]{};
    for (unsigned mask = 1; mask < 128; ++mask) {
        unsigned n = 0, last = ~0u;
        for (unsigned i = 0; i < 7; ++i) {
            if (!(mask & (1u << i))) continue;
            if (last == vcd[i]) {
                words[n - 1].data &= ~Commit;
                words[n - 1].wait = 0;
            }
            words[n++] = {addresses[i], votes[i] | Commit, 1};
            last = vcd[i];
        }
        run(words, n);
    }
    for (TcsWord rail : {TcsWord{0x300d0,3,1}, TcsWord{0x30000,9,1}, TcsWord{0x30060,6,1}}) {
        const unsigned max = rail.data;
        for (rail.data = 0; rail.data <= max; ++rail.data) run(&rail, 1);
        reject(&rail, 1);
        rail = {rail.address, 1, 0};
        reject(&rail, 1);
    }
    reject(nullptr, 1);
    reject(words, 0);
    reject(words, 8);
    for (TcsWord bad : {TcsWord{0x50050, Commit | Valid | 1, 1}, TcsWord{0x50000,Commit,1},
                        TcsWord{0x50008,Commit | Valid | 2,1}, TcsWord{0x50068,Commit | Valid | 2,1},
                        TcsWord{0x50034,Commit | 1,1}, TcsWord{0x50034,Commit | Valid,1},
                        TcsWord{0x50034,0xffffffff,1}, TcsWord{0x30010,1,1}}) reject(&bad, 1);
    for (unsigned i = 0; i < 7; ++i) {
        words[i].wait ^= 1; reject(words, 7); words[i].wait ^= 1;
        words[i].data ^= Commit; reject(words, 7); words[i].data ^= Commit;
    }
    TcsWord badPair[] = {words[0],words[0]};
    reject(badPair, 2);
    badPair[0] = words[6];
    reject(badPair, 2);
    badPair[0] = {0x30060, 1, 1};
    reject(badPair, 2);
    for (unsigned field : {0u, Irq, Pending, Wait, Control, Enable, Idle, Msg, Msg + 4, Msg + 8,
                           0xd24u, 0x126cu}) {
        Bus bus(words, 7);
        bus.at(field) = ~0u;
        assert(issueTcs(bus, words, 7) == TcsResult::Busy && !bus.writes);
    }
    Bus unstable(words, 7, Drift);
    assert(issueTcs(unstable, words, 7) == TcsResult::Busy && !unstable.writes);
    Bus denied(words, 7);
    denied.live = false;
    assert(issueTcs(denied, words, 7) == TcsResult::Unknown && !denied.writes);
    for (Fault f : {NoIrq, LostIrq, Sibling, Partial, StatusError, BusyIdle, AlterWord, AlterMask, NoClear, Reset}) {
        Bus bus(words, 7, f);
        assert(issueTcs(bus, words, 7) == TcsResult::Unknown && bus.triggers == 1);
        assert(bus.clears == (f == NoClear ? 1u : 0u));
        if (f == NoIrq || f == Partial || f == StatusError || f == BusyIdle) assert(bus.delays == 1999);
    }
    const unsigned writes = run(words, 7, Late);
    for (unsigned i = 1; i <= writes; ++i) {
        Bus bus(words, 7, Revoke, i);
        assert(issueTcs(bus, words, 7) == TcsResult::Unknown && bus.writes == i);
    }
    printf("PASS: MPSS active TCS1, %u cases, %u revocations\n", cases, writes);
}
