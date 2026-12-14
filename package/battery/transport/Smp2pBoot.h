// SPDX-License-Identifier: BSD-2-Clause-Patent
// One AP owner on the D94AP worker before DSP startup. See docs/official-smp2p.md.
#pragma once
#include "Smp2pEndpoint.h"

namespace nx769j_power {
// This worker is the sole AP allocator in the supervised RAM kernel. Refuse an
// existing token, including AP token 1. Other processors share TCSR mutex 3.
template<class Bus>
class Smp2pBoot {
    using Endpoint = Smp2pEndpoint;
    using Action = Endpoint::Action;
    enum class Phase { Initial, Held, Released, Finished };
    Phase phase = Phase::Initial;
    Bus &bus;
    volatile uint32_t *memory;
    Endpoint endpoint;

    static constexpr uint32_t Region = 0x19f000, Bytes = 0x60000, Used = 0x4060;
    static constexpr unsigned Index = 3, Token = 1;

    // Item 429 must be the first allocation after the two inherited GLINK items.
    // Restrict preparation to the exact NX769J pre-start state observed on RAM35.
    bool layout(bool published) const {
        SmemWindow window{memory, SmemSize};
        auto r = window.reader(512);
        Smp2pLayout edge{};
        if (!edge.scan(r) || edge.in || edge.out != (published ? Offset : 0)) return false;
        const auto &p = edge.part;
        if (p.offset != Region || p.size != Bytes || p.cached != Bytes || p.cacheline != 32 ||
            p.uncached != Used + (published ? Smp2pLayout::Extent : 0)) return false;
        // Both inherited headers and the four shared FIFO cursors must agree.
        const volatile uint32_t *base = memory + Region / 4;
        if (base[8] != ((478u << 16) | 0xa5a5) || base[9] != 32 || base[10] ||
            base[20] != ((479u << 16) | 0xa5a5) || base[21] != 0x4000 || base[22] ||
            base[12] || base[13] || base[14] || base[15]) return false;
        if (published) {
            const volatile uint32_t *item = memory + Offset / 4;
            constexpr uint32_t master[] = {0x504d5324, 0x101, 2u << 16, 0x10010, 0,
                                           0x7473616d, 0x6b2d7265, 0x656e7265, 0x6c};
            for (unsigned i = 0; i < Smp2pLayout::Data / 4; ++i) {
                if (item[i] != (i < sizeof(master) / sizeof(master[0]) ? master[i] : 0)) return false;
            }
        }
        return !houji_smem_same_header(&r, &edge.part);
    }
    static Smp2pBoot &self(void *ctx) { return *static_cast<Smp2pBoot *>(ctx); }
    static bool allowed(void *ctx, uint64_t gen, Action action) {
        auto &s = self(ctx);
        if (gen != 1 || action != Action::Prepare || s.phase == Phase::Finished || !s.bus.open()) return false;
        if (!s.layout(s.phase == Phase::Released)) return false;
        return s.phase != Phase::Held || s.bus.lockRead() == Token;
    }
    static bool acquire(void *ctx, uint32_t index) {
        auto &s = self(ctx);
        if (index != Index || s.phase != Phase::Initial || !s.bus.mapMutex()) return false;
        s.bus.enter();
        s.before = s.bus.lockRead();
        if (!s.before) {
            s.bus.lockWrite(Token);
            s.claim = s.bus.lockRead();
            if (s.claim == Token) {
                s.phase = Phase::Held;
                return true;
            }
        }
        s.bus.leave();
        return false;
    }
    static bool release(void *ctx, uint32_t index) {
        auto &s = self(ctx);
        if (index != Index || s.phase != Phase::Held) return false;
        const bool owned = s.bus.lockRead() == Token;
        if (owned) {
            s.bus.lockWrite(0);
            s.after = s.bus.lockRead();
        }
        s.bus.leave();
        s.phase = Phase::Released;
        return owned && s.after == 0;
    }
    static bool notify(void *ctx, uint32_t client, uint32_t signal) {
        auto &s = self(ctx);
        if (s.phase != Phase::Released || client != 3 || signal != 2 || s.notified) return false;
        s.bus.ring((client << 16) | signal);
        s.notified = true;
        return true;
    }
public:
    static constexpr uint32_t Address = 0x1f40000 + Index * 0x1000, Offset = Region + Used + 16;
    uint32_t before = ~0u, claim = ~0u, after = ~0u;
    bool notified = false;
    Smp2pBoot(Bus &b, volatile uint32_t *ram) : bus(b), memory(ram) {}
    // Revalidate the complete published object and inherited idle endpoints
    // after the UFS worker wakes. Never adopt an existing remote processor.
    static bool published(Bus &bus, volatile uint32_t *ram) {
        return ram && bus.open() && Smp2pBoot(bus, ram).layout(true);
    }
    Endpoint::Result publish() {
        if (phase != Phase::Initial) return Endpoint::Result::Stale;
        const auto result = endpoint.prepare(1, {memory, SmemBase, SmemSize, this, allowed, acquire, release, notify});
        phase = Phase::Finished;
        endpoint.disconnect(1);
        return result;
    }
};
} // namespace nx769j_power
