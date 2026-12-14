// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "MappedEdge.h"
#include "../Smp2pEndpoint.h"

namespace nx769j_power {
// Reconstruct the RAM34 descriptor and TX positions. The free gap is
// synthetic. The AP appends 429 first, then the peer appends 443 and 480.
struct Smp2pEdge : MappedEdge {
    using Action = Smp2pEndpoint::Action;
    static constexpr unsigned Free = Tx + TxSize - Part, Ap = Part + Free + 16, Peer = Ap + 360;
    uint32_t *ap = mem + Ap / 4, *toc = mem + Table / 4;
    unsigned grants = 0, attempts = 0, releases = 0, bells = 0, denyAt = 0;
    bool held = false, busy = false, unlockOk = true, signalOk = true;
    void (*onCheck)(Smp2pEdge &) = nullptr;
    Action action{};

    Smp2pEdge() : MappedEdge(false) {
        part[3] = Free;
        std::memset(ap - 4, 0, 2 * 360);
        in = mem + Peer / 4;
    }

    void addAp() {
        item(Ap, 429, 344, 4);
        part[3] = Free + 360;
        ap[0] = 0x504d5324;
        ap[1] = 0x101;
        ap[2] = 2u << 16;
        ap[3] = 16;
    }

    void addPeer() {
        assert(part[3] == Free + 360);
        item(Peer, 443, 344, 4);
        part[3] += 360;
        in[0] = 0x504d5324;
        in[1] = 0x101;
        in[2] = 2;
        in[3] = 0x10010;
        std::memcpy(in + 5, "slave-kernel", 13);
    }

    static bool allow(void *ctx, uint64_t generation, Action action) {
        auto &m = *static_cast<Smp2pEdge *>(ctx);
        assert(generation);
        m.action = action;
        if (m.held && m.onCheck) m.onCheck(m);
        return ++m.grants != m.denyAt;
    }
    static bool lock(void *ctx, uint32_t id) {
        auto &m = *static_cast<Smp2pEdge *>(ctx);
        assert(id == 3 && !m.held);
        ++m.attempts;
        m.held = !m.busy;
        return m.held;
    }
    static bool release(void *ctx, uint32_t id) {
        auto &m = *static_cast<Smp2pEdge *>(ctx);
        assert(id == 3 && m.held);
        ++m.releases;
        m.held = false;
        return m.unlockOk;
    }
    static bool bell(void *ctx, uint32_t client, uint32_t signal) {
        auto &m = *static_cast<Smp2pEdge *>(ctx);
        assert(client == 3 && signal == 2 && !m.held && m.releases);
        assert(m.part[3] >= Free + 360 && m.ap[0] == 0x504d5324 && (m.ap[1] & 255) == 1);
        ++m.bells;
        return m.signalOk;
    }
    Smp2pEndpoint::Owner smpOwner() { return {mem, SmemBase, sizeof(mem), this, allow, lock, release, bell}; }
};
} // namespace nx769j_power
