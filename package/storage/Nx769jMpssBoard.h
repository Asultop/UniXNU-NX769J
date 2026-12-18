// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J AP endpoint. No writable mapping before a sealed firmware match
// and a live platform grant for the same final memory map.
#pragma once
#include "Nx769jMpssEdge.h"
#include "Nx769jMpssHandoff.h"
#include "../battery/transport/SmemArbiter.h"
#include "../../firmware/charger/owner/NxMpssRecord.h"

namespace nx_mpss {
namespace {
class Board {
    Platform p{};
    const volatile NX_MPSS_RECORD *record = nullptr;
    IOMemoryMap *maps[3]{};
    nx769j_smem::Mutex guard{};
    Edge edge{};
    bool attempted = false, closed = false, pin = false;

    static Board &self(void *ctx) { return *static_cast<Board *>(ctx); }
    static Board &viaEdge(void *ctx) { return self(static_cast<Edge *>(ctx)->context()); }
    bool live(uint64_t gen) const {
        return !closed && gen && gen == p.generation && NxMpssUsable(record) &&
               record->Generation == gen && p.owns(p.context, gen);
    }
    volatile uint32_t *map(unsigned slot, uint64_t base, unsigned bytes) {
        if (!live(p.generation)) return nullptr;
        auto *mem = IODeviceMemory::withRange(base, bytes);
        if (!mem) return nullptr;
        auto *m = maps[slot] = mem->map(kIOMapAnywhere | kIOMapInhibitCache);
        OSSafeReleaseNULL(mem);
        if (!m || !m->getVirtualAddress() || (m->getVirtualAddress() & 3) ||
            m->getLength() != bytes || m->getPhysicalAddress() != base) return nullptr;
        return reinterpret_cast<volatile uint32_t *>(m->getVirtualAddress());
    }
    static bool owned(void *ctx, uint64_t gen) { return self(ctx).live(gen); }
    static bool lock(void *ctx, uint64_t gen) {
        auto &b = self(ctx);
        if (!b.live(gen)) return false;
        auto *word = reinterpret_cast<volatile uint32_t *>(b.maps[2]->getVirtualAddress());
        return b.guard.lock(nx769j_smem::Modem, word, [&] { return b.live(gen); });
    }
    static bool held(void *ctx, uint64_t gen) {
        auto &b = self(ctx);
        return b.live(gen) && b.guard.held();
    }
    static bool unlock(void *ctx, uint64_t gen) {
        auto &b = self(ctx);
        // Revocation still requires local release. An ambiguous hardware
        // release pins the mapping and the resource grant until reboot.
        if (!b.guard.unlock()) b.pin = true;
        return !b.pin && b.live(gen);
    }
    bool stop() {
        if (!edge.requestStop()) return false;
        for (unsigned n = 0; n < 5000 && edge.healthy(); ++n) {
            if (edge.stopAcknowledged()) return edge.clearStop();
            IOSleep(1);
        }
        return false;
    }
    static bool request(void *ctx, Request step, const nx769j_baseband_contract *c, uint64_t pa) {
        auto &b = viaEdge(ctx);
        if (c != &nx769j_baseband_sm8650 || !b.edge.healthy() || pa != b.record->Metadata)
            return false;
        if (step == Request::Stop) {
            if (!b.stop()) return false;
        } else if (!b.edge.stillCold()) return false;
        return b.p.request(b.p.context, step, c, pa) && b.edge.healthy() &&
               (step == Request::Stop || b.edge.stillCold());
    }
    static bool shutdown(void *ctx) { return viaEdge(ctx).release(); }

public:
    bool registered() const { return p.owns != nullptr; }
    void attach(const Platform &platform, const volatile NX_MPSS_RECORD &box) {
        p = platform;
        record = &box;
    }
    bool prepare(Owner &owner, unsigned family) {
        if (attempted || !registered() || family != p.family || !live(p.generation)) return false;
        attempted = true;
        const auto &c = nx769j_baseband_sm8650;
        if (c.smem.base != 0x81d00000 || c.smem.size != 0x200000 ||
            c.glink_mbox_client != 2 || c.glink_mbox_signal || c.smp2p_mbox_signal != 2 ||
            c.smp2p_smem_in != 435 || c.smp2p_smem_out != 428) return false;
        auto *ram = map(0, c.smem.base, 0x200000);
        if (!ram || !live(p.generation) || !Edge::canPrepare(ram)) return false;
        auto *ipcc = map(1, 0x406000, 4096);
        if (!ipcc || !map(2, nx769j_smem::Mutex::Address, 4096) ||
            !edge.prepare({this, p.generation, ram, ipcc, owned, lock, held, unlock})) return false;
        const auto io = edge.io();
        if (!io.owns) return false;
        owner = {io, family, request, shutdown};
        return true;
    }
    bool release() {
        if (pin || closed || guard.active() || !registered()) return false;
        closed = true;
        if (!p.shutdown(p.context)) return false;
        for (auto *&mapping : maps) if (mapping) OSSafeReleaseNULL(mapping);
        return true;
    }
};
} // namespace
} // namespace nx_mpss
