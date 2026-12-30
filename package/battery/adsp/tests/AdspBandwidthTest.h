// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included by the ADSP host suite with its independent CMD-DB fixture.
#pragma once
#include "../AdspBandwidthTransaction.h"
#include <cassert>
#include <cstdio>
#include <initializer_list>
#include <type_traits>

namespace bcm_test {
using namespace nx769j_power;
using B = AdspBcm;
using Source = B::Source;
using Reply = B::Reply;
using Result = B::Result;
constexpr unsigned lpass = AdspBandwidth::Lpass, crypto = AdspBandwidth::Crypto;
constexpr uint32_t address[] = {0x50050, 0x50034, 0x5001c, 0x50010, 0x50008, 0x50004, 0x50000, 0x50068};

struct Owner;
using Tx = AdspBandwidthTransaction<Owner>;
struct Owner {
    B::State state{};
    B::Batch last{};
    uint64_t generation = 42;
    unsigned acquires = 0, submits = 0, retires = 0, snapshots = 0, releases = 0;
    bool held = false, deny = false, denyRelease = false, loseSubmit = false;
    unsigned loseSnapshot = 0, failSnapshot = 0;
    uint32_t corrupt = 0;
    Reply reply = Reply::Complete;
    Tx *reenter = nullptr;

    Owner() {
        // Writer history, including asymmetric X/Y and explicit zero releases.
        constexpr uint32_t prior[] = {0x60008001, 0x40000000, 0x20000003, 0x60004001,
                                      0, 0x60004002, 0x60004001, 0x40000000};
        for (unsigned i = 0; i < 8; ++i) state.rows[i] = {address[i], prior[i], Source::OwnedActive};
    }
    uint64_t acquire() {
        assert(!held);
        ++acquires;
        if (deny) return 0;
        held = true;
        return ++generation;
    }
    bool owned(uint64_t id) const { return held && id == generation; }
    bool snapshot(uint64_t id, B::State &out) {
        assert(owned(id));
        out = state;
        if (++snapshots == loseSnapshot) ++generation;
        return snapshots != failSnapshot;
    }
    bool release(uint64_t id) {
        assert(owned(id));
        ++releases;
        if (denyRelease) return false;
        held = false;
        return true;
    }
    Reply submit(uint64_t id, const B::Batch &batch) {
        assert(owned(id) && batch.count && batch.count <= 8);
        ++submits;
        last = batch;
        if (reenter) {
            assert(reenter->request(crypto) == Result::Busy);
            assert(reenter->withdraw(lpass) == Result::Busy);
            assert(reenter->resume() == Result::Busy && reenter->rollback() == Result::Busy);
        }
        if (loseSubmit) ++generation;
        return complete(batch);
    }
    Reply retire(uint64_t id, const B::Batch &batch) {
        assert(owned(id) && batch.count == last.count);
        for (unsigned i = 0; i < batch.count; ++i) {
            assert(batch.commands[i].address == last.commands[i].address);
            assert(batch.commands[i].data == last.commands[i].data);
        }
        ++retires;
        return complete(batch);
    }
    Reply complete(const B::Batch &batch) {
        if (reply != Reply::Complete) return reply;
        for (unsigned i = 0; i < batch.count; ++i) {
            const auto &c = batch.commands[i];
            unsigned j = 0;
            while (j < 8 && address[j] != c.address) ++j;
            assert(j < 8 && c.wait == (c.data >> 30));
            state.rows[j].data = c.data;
        }
        state.rows[6].data ^= corrupt;
        return reply;
    }
    void expect(std::initializer_list<B::Command> commands) const {
        assert(last.count == commands.size());
        unsigned i = 0;
        for (const auto &expected : commands) {
            const auto &actual = last.commands[i++];
            assert(actual.address == expected.address && actual.data == expected.data);
        }
    }
};
static_assert(!std::is_copy_constructible<Tx>::value && !std::is_copy_assignable<Tx>::value);

inline void coldStart(uint32_t *words) {
    Owner b;
    CmdDb db{words, 0};
    Tx tx(b);
    assert(tx.begin(db) == Result::Ok && tx.held());
    assert(tx.request(crypto) == Result::Ok);
    b.expect({{0x50000, 0x6fffffff}, {0x50008, 0x20000001}, {0x50004, 0x6fffffff},
              {0x5001c, 0x2fffffff}, {0x50010, 0x6fffffff}, {0x50034, 0x6fffffff}, {0x50068, 0x60000001}});
    assert(tx.withdraw(crypto) == Result::Ok);
    b.expect({{0x50000, 0x60004001}, {0x50008, 0}, {0x50004, 0x60004002},
              {0x5001c, 0x20000003}, {0x50010, 0x60004001}, {0x50034, 0x40000000}, {0x50068, 0x40000000}});
    assert(tx.held() && !tx.paths());
    b.reenter = &tx;
    assert(tx.request(lpass) == Result::Ok && tx.paths() == lpass);
    b.expect({{0x50000, 0x6fffffff}, {0x50004, 0x6fffffff}, {0x50050, 0x6fffffff}, {0x50068, 0x60000001}});
    assert(tx.request(crypto) == Result::Ok && tx.paths() == 3);
    b.expect({{0x50008, 0x60000001}, {0x5001c, 0x2fffffff}, {0x50010, 0x6fffffff}, {0x50034, 0x6fffffff}});
    assert(tx.request(crypto) == Result::Ok && tx.withdraw(crypto) == Result::Ok && b.submits == 4);
    assert(tx.withdraw(crypto) == Result::Ok && tx.paths() == lpass);
    b.expect({{0x50008, 0x40000000}, {0x5001c, 0x20000003}, {0x50010, 0x60004001}, {0x50034, 0x40000000}});
    assert(tx.withdraw(lpass) == Result::Ok && !tx.paths());
    b.expect({{0x50000, 0x60004001}, {0x50004, 0x60004002}, {0x50050, 0x60008001}, {0x50068, 0x40000000}});
    assert(tx.rollback() == Result::Ok && !tx.held() && !b.held && b.submits == 6);
    assert(b.acquires == 1 && b.releases == 1 && tx.rollback() == Result::Ok);
}

inline void guards(uint32_t *words) {
    Owner b;
    CmdDb db{words, 0};
    Tx tx(b);
    assert(tx.request(lpass) == Result::Invalid && tx.withdraw(crypto) == Result::Invalid);
    assert(tx.resume() == Result::Invalid);
    words[144/4 + 48] ^= 1;
    assert(tx.begin(db) == Result::Invalid && !b.acquires);
    words[144/4 + 48] ^= 1;
    b.deny = true;
    assert(tx.begin(db) == Result::Busy && !tx.held() && !b.snapshots);
    b.deny = false;
    b.failSnapshot = 1;
    assert(tx.begin(db) == Result::Unknown && !tx.held());
    const auto original = b.state;
    auto reject = [&]() {
        CmdDb fresh{words, 0};
        assert(tx.begin(fresh) == Result::Unknown && !tx.held() && !b.held && !b.submits);
        b.state = original;
    };
    for (auto &r : b.state.rows) { r.source = Source::ReadResponse; r.data = 0; }
    reject(); // RAM38 pairs were all zero.
    for (auto &r : b.state.rows) {
        for (auto source : {Source::Unknown, Source::ReadResponse, Source::External}) {
            r.source = source;
            reject();
        }
        r.address ^= 4;
        reject();
        for (auto bad : {~0u, 0xdeaddeadu, 0xffffdeadu, 0x80000000u, 0x10000000u, 0x20000000u, 1u}) {
            r.data = bad;
            reject();
        }
    }
    for (unsigned i : {4u, 7u}) for (auto bad : {0x20000002u, 0x20000004u, 0x20004001u}) {
        b.state.rows[i].data = bad;
        reject();
    }
    b.state.rows[4].data = 0x20000003;
    reject();
    for (unsigned i : {3u, 5u, 6u}) {
        b.state.rows[i].data = 0x40000000; // No post-sync keepalive.
        reject();
    }
    assert(tx.begin(db) == Result::Ok && tx.begin(db) == Result::Busy);
    for (unsigned path : {0u, 3u, ~0u}) {
        assert(tx.request(path) == Result::Invalid && tx.withdraw(path) == Result::Invalid);
    }
    assert(tx.withdraw(lpass) == Result::Invalid && tx.withdraw(crypto) == Result::Invalid && !b.submits);
    assert(tx.request(lpass) == Result::Ok && tx.request(lpass) == Result::Invalid && b.submits == 1);
    assert(tx.rollback() == Result::Ok && !tx.held() && b.submits == 2);
}

inline void interruptions(uint32_t *words) {
    // Hold both the batch and the lease across uncertainty in a raise,
    // withdrawal and final rollback. Only retire() may resolve that batch.
    for (unsigned phase = 0; phase < 3; ++phase) {
        Owner b;
        Tx tx(b);
        CmdDb db{words, 0};
        assert(tx.begin(db) == Result::Ok);
        if (phase) assert(tx.request(crypto) == Result::Ok);
        b.reply = Reply::Uncertain;
        const auto rc = !phase ? tx.request(crypto) : phase == 1 ? tx.withdraw(crypto) : tx.rollback();
        assert(rc == Result::Pending && tx.pending() && tx.held());
        const unsigned submits = b.submits;
        assert(tx.request(lpass) == Result::Pending && tx.withdraw(crypto) == Result::Pending);
        assert(tx.rollback() == Result::Pending && tx.resume() == Result::Pending);
        assert(b.submits == submits && b.retires == 1 && !b.releases);
        b.reply = Reply::Complete;
        assert(tx.resume() == Result::Ok && !tx.pending() && b.retires == 2 && b.submits == submits);
        assert(tx.paths() == (!phase ? crypto : 0u) && tx.held() == (phase != 2));
        assert(tx.rollback() == Result::Ok && b.submits == 2 && b.releases == 1);
    }
    Owner b;
    Tx tx(b);
    CmdDb db{words, 0};
    assert(tx.begin(db) == Result::Ok);
    b.reply = Reply::NotIssued;
    assert(tx.request(lpass) == Result::NotIssued && !tx.paths() && !tx.pending());
    b.reply = Reply::Complete;
    assert(tx.request(lpass) == Result::Ok);
    b.reply = Reply::NotIssued;
    assert(tx.rollback() == Result::NotIssued && tx.held() && tx.paths() == lpass);
    b.reply = Reply::Complete;
    assert(tx.rollback() == Result::Ok && !tx.held() && b.releases == 1);
}

inline void conflicts(uint32_t *words) {
    for (unsigned i = 0; i < 8; ++i) {
        Owner b;
        Tx tx(b);
        CmdDb db{words, 0};
        assert(tx.begin(db) == Result::Ok && tx.request(lpass) == Result::Ok);
        b.state.rows[i].data ^= 1; // Also reject a change outside the current path.
        assert(tx.withdraw(lpass) == Result::Lost && tx.held());
        b.state.rows[i].data ^= 1;
        assert(tx.rollback() == Result::Lost && b.submits == 1 && !b.releases);
    }
    for (unsigned i = 0; i < 7; ++i) {
        Owner b;
        Tx tx(b);
        CmdDb db{words, 0};
        if (i < 3) b.loseSnapshot = i + 1;
        if (i == 3) b.loseSubmit = true;
        if (i == 4) b.corrupt = 1; // Transport claims completion with the wrong MC0.
        if (i == 5) b.denyRelease = true;
        auto rc = tx.begin(db);
        if (rc == Result::Ok) rc = tx.request(crypto);
        if (i == 6) ++b.generation;
        if (rc == Result::Ok) rc = tx.rollback();
        assert(rc == Result::Lost && tx.held());
        if (i != 6) assert(!tx.paths());
        const auto calls = b.snapshots + b.submits + b.releases;
        b.denyRelease = false;
        b.generation = 43;
        assert(tx.rollback() == Result::Lost && tx.held());
        assert(b.snapshots + b.submits + b.releases == calls && b.held);
    }
}

// All 256 subsets of already sufficient votes, both acquisition orders,
// either withdrawal order or a single rollback of both paths.
inline void combinations(uint32_t *words) {
    constexpr uint32_t full[] = {0x2fffffff, 0x2fffffff, 0x2fffffff, 0x2fffffff,
                                 0x20000001, 0x2fffffff, 0x2fffffff, 0x20000001};
    constexpr unsigned vcd[] = {10, 6, 3, 3, 1, 1, 0, 12};
    unsigned count = 0;
    for (unsigned mask = 0; mask < 256; ++mask) for (auto first : {lpass, crypto}) {
        for (auto drop : {0u, lpass, crypto}) {
            Owner b;
            for (unsigned i = 0; i < 8; ++i) {
                if (mask & (1u << i)) b.state.rows[i].data = (i == 7 ? 0x60000003u : full[i] | 0x40000000u);
            }
            const auto initial = b.state;
            Tx tx(b);
            CmdDb db{words, 0};
            assert(tx.begin(db) == Result::Ok);
            unsigned prior = 0, submissions = 0;
            auto check = [&](unsigned paths) {
                assert(tx.paths() == paths);
                const unsigned selected = ((paths & lpass ? 0xe1u : 0u) | (paths & crypto ? 0xfeu : 0u)) & ~mask;
                unsigned changes = selected ^ prior;
                prior = selected;
                for (unsigned i = 0; i < 8; ++i) {
                    const auto want = selected & (1u << i) ? full[i] : initial.rows[i].data & ~0x40000000u;
                    assert((b.state.rows[i].data & ~0x40000000u) == want);
                }
                if (!changes) { assert(b.submits == submissions); return; }
                ++submissions;
                assert(b.submits == submissions);
                int previous = -1;
                for (unsigned i = 0; i < b.last.count; ++i) {
                    const auto &cmd = b.last.commands[i];
                    unsigned j = 0;
                    while (j < 8 && cmd.address != address[j]) ++j;
                    assert(j < 8 && (changes & (1u << j)) && int(vcd[j]) >= previous);
                    changes ^= 1u << j;
                    previous = int(vcd[j]);
                    bool tail = true;
                    for (unsigned n = 0; n < 8; ++n)
                        if ((changes & (1u << n)) && vcd[n] == vcd[j]) tail = false;
                    assert(cmd.wait == unsigned(tail));
                }
                assert(!changes);
            };
            assert(tx.request(first) == Result::Ok);
            check(first);
            assert(tx.request(3 ^ first) == Result::Ok);
            check(3);
            if (drop) {
                assert(tx.withdraw(drop) == Result::Ok);
                check(3 ^ drop);
            }
            assert(tx.rollback() == Result::Ok && !tx.held() && b.releases == 1);
            check(0);
            ++count;
        }
    }
    std::printf("AdspBandwidth: %u overlap and exact withdrawal scenarios passed\n", count);
}

inline void partialAndRefresh(uint32_t *words) {
    for (unsigned prefix = 1; prefix < 7; ++prefix) {
        Owner b;
        Tx tx(b);
        CmdDb db{words, 0};
        assert(tx.begin(db) == Result::Ok && tx.request(crypto) == Result::Ok);
        b.reply = Reply::Uncertain;
        assert(tx.withdraw(crypto) == Result::Pending);
        // Simulate effects up to a VCD boundary, or inside a multiword VCD.
        auto partial = b.last;
        partial.count = prefix;
        b.reply = Reply::Complete;
        b.complete(partial);
        b.reply = Reply::Uncertain;
        assert(tx.resume() == Result::Pending && tx.rollback() == Result::Pending);
        assert(tx.held() && tx.pending() && tx.paths() == crypto && b.submits == 2 && !b.releases);
        // A spurious pre-trigger refusal conflicts with the partial effects.
        b.reply = Reply::NotIssued;
        assert(tx.resume() == Result::Lost && tx.rollback() == Result::Lost);
        assert(tx.held() && b.submits == 2 && !b.releases);
    }
    Owner b;
    Tx tx(b);
    CmdDb db{words, 0};
    assert(tx.begin(db) == Result::Ok && tx.request(lpass) == Result::Ok);
    assert(tx.rollback() == Result::Ok && !tx.held());
    b.state.rows[0].data = 0x60000012;
    b.state.rows[7].data = 0x60000003;
    assert(tx.begin(db) == Result::Ok && tx.request(lpass) == Result::Ok);
    assert(tx.rollback() == Result::Ok && !tx.held() && b.acquires == 2 && b.releases == 2);
    b.expect({{0x50000, 0x60004001}, {0x50004, 0x60004002}, {0x50050, 0x60000012}});
    assert(b.state.rows[7].data == 0x60000003);
}

inline void retainedMemory(uint32_t *words) {
    for (unsigned value=0; value<256; ++value) {
        const bool ok = value==0 || value==1 || value==3 || value==8 || value==9 || value==11;
        assert(B::acvMask(value)==ok);
    }
    for (unsigned first : {lpass, crypto}) for (unsigned prior : {8u,9u,11u}) {
        Owner b;
        CmdDb db{words, 0};
        Tx tx(b);
        // Model an owner with a confirmed command history and the R311
        // payloads. An ordinary read of those words remains insufficient.
        const uint32_t values[] = {0,0,0,0x20004001,0x20000001,
                                   0x2113e6ac,0x2113e6ac,B::Valid|prior};
        for (unsigned i=0;i<8;++i) b.state.rows[i].data=values[i];
        b.state.rows[7].source=Source::ReadResponse;
        assert(tx.begin(db)==Result::Unknown && !tx.held() && !b.submits);
        b.state.rows[7].source=Source::OwnedActive;
        assert(tx.begin(db)==Result::Ok);
        assert(tx.request(first)==Result::Ok);
        const unsigned enabled = B::Valid | prior | B::AcvEnable;
        assert((b.state.rows[7].data & ~B::Commit)==enabled);
        assert(tx.request(first==lpass ? crypto : lpass)==Result::Ok);
        assert(tx.withdraw(first)==Result::Ok);
        assert((b.state.rows[7].data & ~B::Commit)==enabled);
        assert(tx.rollback()==Result::Ok && !tx.held());
        for (unsigned i=0;i<8;++i) assert((b.state.rows[i].data & ~B::Commit)==values[i]);
    }
    std::puts("PASS 256 ACV masks and six exact AP memory restorations");
}

inline void run(uint32_t *words) {
    retainedMemory(words);
    coldStart(words);
    guards(words);
    interruptions(words);
    conflicts(words);
    partialAndRefresh(words);
    combinations(words);
}
} // namespace bcm_test
