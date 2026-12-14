// SPDX-License-Identifier: BSD-2-Clause-Patent
// Replay the live, verified modem split against a simulated platform.
#pragma once
#include "../AdspBoot.h"
namespace nx769j_power {
struct Replay {
    const FirmwarePair &pair;
    unsigned fail = 0, calls = 0, loads = 0, bytes = 0, shutdown = 0;
    bool owner = true, bw = true, on = false, raised = false, released = false, drop = false;
    AdspBoot::Peer result = AdspBoot::HandedOver;
    AdspBoot::Reply failure = AdspBoot::Rejected;
    bool coldOwner() const { return owner; }
    bool supply() const { return true; }
    bool bandwidth() const { return bw; }
    void dropScm() { drop = true; }
    bool prepareQ6() const { return calls == 2 && loads == 1; }
    bool request(bool value) { assert(value != on); on = value; return true; }
    bool raise() { assert(on && loads == 1 && calls == 2); return raised = true; }
    bool releaseProxies() { released = true; raised = false; return true; }
    bool publish() const { return calls == 5 && loads == 56; }
    AdspBoot::Peer service() const { assert(on && raised && calls == 6); return result; }
    AdspBoot::Reply pas(AdspBoot::Op op, unsigned id, uint64_t a, uint64_t b) {
        if (op == AdspBoot::Shutdown) {
            assert(!a && !b && (!shutdown || (shutdown == 1 && id == 36)));
            shutdown = shutdown * 100 + id;
            return AdspBoot::Accepted;
        }
        const bool dtb = calls < 3;
        assert(id == (dtb ? 36u : 1u));
        if (calls % 3 == 0) assert(op == AdspBoot::Init && !b && a == (dtb ? pair.dtb : pair.dsp).physical);
        if (calls % 3 == 1) assert(op == AdspBoot::Setup && a == (dtb ? NX_ADSP_DTB_BASE : NX_ADSP_BASE) &&
                                   b == (dtb ? 0xe000 : NX_ADSP_SIZE));
        if (calls % 3 == 2) assert(op == AdspBoot::Auth && !a && !b && raised && on);
        return ++calls == fail ? failure : AdspBoot::Accepted;
    }
    bool place(unsigned id, uint32_t address, const uint8_t *source, uint32_t count) {
        assert(source == pair.image + (address - NX_ADSP_DTB_BASE));
        assert(loads ? (id == 1 && calls == 5) : (id == 36 && count == 56464 && calls == 2));
        bytes += count;
        ++loads;
        return true;
    }
};
inline void replayBoot(const FirmwarePair &pair, unsigned expected) {
    constexpr uint64_t base = 0x8c0004000ULL;
    for (unsigned failure = 0; failure <= 6; ++failure) {
        Replay p{pair};
        p.fail = failure;
        AdspBoot boot;
        auto rc = boot.start(p, pair, base, 0x80000000);
        assert(!boot.pinned && p.drop && p.released);
        if (!failure) {
            assert(rc == AdspBoot::Ready && p.bytes == expected && p.on && boot.running && boot.handedOver);
            assert(boot.start(p, pair, base, 0x80000000) == AdspBoot::Refused && p.calls == 6);
        } else {
            assert(rc != AdspBoot::Ready && !p.on && !boot.running);
            assert(p.shutdown == (failure == 1 ? 0u : failure < 5 ? 36u : 136u));
            AdspBoot uncertain;
            Replay lost{pair};
            lost.fail = failure;
            lost.failure = AdspBoot::Unknown;
            assert(uncertain.start(lost, pair, base, 0x80000000) == AdspBoot::Uncertain);
            assert(uncertain.pinned == (failure < 4 ? 1u : 3u) && !lost.shutdown && !lost.drop);
        }
    }
    for (auto peer : {AdspBoot::Started, AdspBoot::Fault, AdspBoot::Waiting}) {
        Replay p{pair};
        p.result = peer;
        AdspBoot boot;
        auto rc = boot.start(p, pair, base, 0x80000000);
        assert(boot.running && p.on && p.raised && !p.shutdown);
        if (peer == AdspBoot::Started) assert(rc == AdspBoot::Ready && !boot.pinned && !boot.handedOver);
        else assert(rc == AdspBoot::NoReady && boot.pinned == 3 && !p.drop);
    }
    for (bool owner : {false, true}) {
        Replay p{pair};
        p.owner = owner;
        p.bw = !owner;
        AdspBoot boot;
        assert(boot.start(p, pair, base, 0x80000000) == AdspBoot::Refused && !p.calls && !p.on);
    }
}
} // namespace nx769j_power
