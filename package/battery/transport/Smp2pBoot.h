// SPDX-License-Identifier: BSD-2-Clause-Patent
// One serialized AP owner on D94AP. See docs/official-smp2p.md.
#pragma once
#include "Smp2pEndpoint.h"
#include "../adsp/AdspBoot.h"

namespace nx769j_power {
// Only after verifying AP ownership and storing zero with a barrier. A
// remote processor may acquire mutex 3 before the AP's readback.
constexpr bool smemMutexReleased(uint32_t after) {
    return after != 1 && after != UINT32_MAX;
}

// Serialize with the other AP clients before examining TCSR mutex 3.
// Refuse an existing token, including AP token 1.
template<class Bus>
class Smp2pBoot {
    using Endpoint = Smp2pEndpoint;
public:
    using Action = Endpoint::Action;
    using Result = Endpoint::Result;
    static constexpr unsigned TimeoutMs = 5000;
    struct Hooks {
        void *context = nullptr;
        // Attest this generation and operation, including under mutex 3.
        bool (*allows)(void *, uint64_t, Action) = nullptr;
        uint64_t (*nowMs)(void *) = nullptr;
        void (*sleepMs)(void *, unsigned) = nullptr;
        uint64_t (*watchdog)(void *) = nullptr; // Optional independent IRQ count.
    };
    struct Report {
        Result last = Result::Stale, request = Result::Stale, clear = Result::Stale;
        Smp2p::Event event{};
        uint64_t watchdogStart = 0, watchdogLast = 0;
        bool monitored = false, watchdogChanged = false, timeout = false, clockLost = false;
    };
private:
    enum class Stage { Idle, Claiming, Prepared, Starting, Online, Retired };
    enum class Phase { Initial, Held, Released };
    Stage stage = Stage::Idle;
    Phase phase = Phase::Initial;
    Bus &bus;
    volatile uint32_t *memory;
    Endpoint endpoint;
    Hooks hooks{};
    Report report_{};
    uint64_t generation = 0, since = 0, lastMs = 0;
    unsigned waits = 0;
    bool mapped = false;

    static constexpr uint32_t Region = 0x19f000, Bytes = 0x60000, Used = 0x4060;
    static constexpr unsigned Index = 3, Token = 1;

    // Item 429 must be the first allocation after the two inherited GLINK items.
    // Restrict preparation to the exact NX769J pre-start state observed on RAM35.
    static bool inspectLayout(const volatile uint32_t *memory, bool published) {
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
    bool layout(bool published) const { return inspectLayout(memory, published); }
    static Smp2pBoot &self(void *ctx) { return *static_cast<Smp2pBoot *>(ctx); }
    static bool allowed(void *ctx, uint64_t gen, Action action) {
        auto &s = self(ctx);
        if (gen != s.generation) return false;
        if (s.hooks.allows) {
            if (!s.hooks.allows(s.hooks.context, gen, action)) return false;
        } else if (action != Action::Prepare) return false;
        if (!s.bus.open()) return false;
        // A live DSP can append 443 and 480 and use the FIFOs. The endpoint
        // checks layout continuity and both snapshots on every transaction.
        if (action == Action::Prepare && !s.layout(s.phase == Phase::Released)) return false;
        return s.phase != Phase::Held || s.bus.lockRead() == Token;
    }
    static bool acquire(void *ctx, uint32_t index) {
        auto &s = self(ctx);
        if (index != Index || s.phase == Phase::Held) return false;
        if (!s.mapped && !s.bus.mapMutex()) return false;
        s.mapped = true;
        s.claim = s.after = ~0u;
        if (!s.bus.enter()) return false;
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
        return owned && smemMutexReleased(s.after);
    }
    static bool notify(void *ctx, uint32_t client, uint32_t signal) {
        auto &s = self(ctx);
        if (s.phase != Phase::Released || client != 3 || signal != 2) return false;
        s.phase = Phase::Initial;
        s.bus.ring((client << 16) | signal);
        s.notified = true;
        return true;
    }

    Result bind(uint64_t gen) {
        generation = gen;
        phase = Phase::Initial;
        before = claim = after = ~0u;
        notified = false;
        return endpoint.prepare(gen, {memory, SmemBase, SmemSize, this, allowed, acquire, release, notify});
    }

    // Check both sides of a transaction. A late sample or a watchdog racing
    // the ACK cannot complete a wait. Cleanup still has its own grant.
    bool healthy(bool timed) {
        if (hooks.watchdog) {
            report_.watchdogLast = hooks.watchdog(hooks.context);
            if (report_.watchdogLast != report_.watchdogStart) report_.watchdogChanged = true;
        }
        const uint64_t now = hooks.nowMs(hooks.context);
        if (now < lastMs) report_.clockLost = true;
        else if (timed && now - since >= TimeoutMs) report_.timeout = true;
        lastMs = now;
        return !report_.clockLost && !report_.timeout && !report_.watchdogChanged;
    }
    bool delay() {
        // Also bound a clock that stops advancing. Never sleep under TCSR.
        if (waits++ >= TimeoutMs) {
            report_.timeout = true;
            return false;
        }
        hooks.sleepMs(hooks.context, 1);
        return true;
    }
    bool progress(bool timed) {
        return healthy(timed) && (report_.last == Result::Ok || report_.last == Result::Waiting ||
                                  report_.last == Result::Busy);
    }
    bool sample(bool timed) {
        if (!healthy(timed)) return false;
        report_.last = endpoint.service(generation, report_.event);
        return progress(timed);
    }
    bool waitStop() {
        do {
            if (!endpoint.stopping()) {
                if (!healthy(true)) return false;
                report_.request = report_.last = endpoint.setStop(generation, true);
                if (!progress(true)) return false;
            }
            // The peer may have answered before the request doorbell returned.
            if (endpoint.stopping()) {
                if (!sample(true)) return false;
                if (report_.last == Result::Ok && lifecycle().stopAck) return true;
            }
        } while (delay());
        return false;
    }
public:
    static constexpr uint32_t Address = 0x1f40000 + Index * 0x1000, Offset = Region + Used + 16;
    uint32_t before = ~0u, claim = ~0u, after = ~0u;
    bool notified = false;
    constexpr Smp2pBoot(Bus &b, volatile uint32_t *ram) : bus(b), memory(ram) {}
    // XNU forbids guarded initialization. Attach the mapping once after
    // the early survey, before any claim or cross-thread handoff.
    bool attach(volatile uint32_t *ram) {
        if (!ram || memory || generation || stage != Stage::Idle) return false;
        memory = ram;
        return true;
    }
    // Write-free cold-layout check. It does not claim mutex 3, publish an AP
    // item, ring a doorbell or bind the endpoint. A launch owner must still
    // acquire and recheck its hardware grant before prepare().
    static bool coldLayout(const volatile uint32_t *ram) {
        return ram && inspectLayout(ram, false);
    }
    bool coldReady() {
        return !generation && memory && bus.open() && coldLayout(memory);
    }
    // Revalidate the complete published object and inherited idle endpoints
    // after the UFS worker wakes. Never adopt an existing remote processor.
    static bool published(Bus &bus, volatile uint32_t *ram) {
        return ram && bus.open() && Smp2pBoot(bus, ram).layout(true);
    }
    // Read-only check before transferring this owner to UFS. A bad scan
    // must survive even if the live cursors return to zero before layout().
    // UFS still runs recheck() under mutex 3 before touching the proxy.
    bool canTransfer(uint64_t gen, int scanResult, const Survey &sample) const {
        return !scanResult && gen == generation && stage == Stage::Prepared && notified && endpoint.bound() &&
               sample.coldTx(true) && sample.offsets[Survey::Out] == Offset &&
               sample.offsets[Survey::Desc] == Region + 48 && sample.offsets[Survey::Tx] == Region + 96 &&
               sample.part.offset == Region && sample.part.size == Bytes && sample.part.cached == Bytes &&
               sample.part.uncached == Used + Smp2pLayout::Extent && sample.part.cacheline == 32 &&
               hooks.allows(hooks.context, gen, Action::Prepare) && bus.open() && layout(true);
    }
    Result publish() {
        if (generation) return Result::Stale;
        const auto result = bind(1);
        stage = Stage::Retired;
        endpoint.disconnect(1);
        return result;
    }

    // Persistent alternative to publish(). Only a pre-claim Busy can be
    // retried in the same generation. Pin the bus, mapping and hook context.
    Result prepare(uint64_t gen, Hooks owner) {
        if (stage == Stage::Claiming) {
            if (gen != generation) return Result::Stale;
        } else if (stage != Stage::Idle || gen <= generation) return Result::Stale;
        if (!owner.allows || !owner.nowMs || !owner.sleepMs) return Result::Invalid;
        hooks = owner;
        report_ = {};
        report_.last = bind(gen);
        if (report_.last == Result::Busy) stage = Stage::Claiming;
        else if (report_.last == Result::Ok) {
            stage = Stage::Prepared;
            if (hooks.watchdog) {
                report_.monitored = true;
                report_.watchdogStart = report_.watchdogLast = hooks.watchdog(hooks.context);
            }
        } else stage = Stage::Retired;
        return report_.last;
    }

    // Recheck the exact AP publication across the worker handoff. Do not
    // service an unauthenticated peer or hold mutex 3 across a proxy call.
    Result recheck(uint64_t gen) {
        if (gen != generation || stage != Stage::Prepared || !endpoint.bound() || !notified)
            return Result::Stale;
        const auto permitted = [&]() {
            return hooks.allows(hooks.context, gen, Action::Prepare) && bus.open();
        };
        Result rc = Result::Denied;
        if (permitted() && healthy(false)) {
            if (!acquire(this, Index)) return Result::Busy;
            if (permitted() && bus.lockRead() == Token) rc = layout(true) ? Result::Ok : Result::Invalid;
            if (!release(this, Index)) rc = Result::UnlockFailed;
            else if (rc == Result::Ok && (!permitted() || !healthy(false))) rc = Result::Denied;
        }
        if (rc != Result::Ok) stage = Stage::Retired;
        report_.last = rc;
        return rc;
    }

    // Supply the actual PAS 1 AUTH_AND_RESET reply for this cold launch.
    // Take the first authenticated sample immediately, even if 443 is late.
    bool begin(uint64_t gen, AdspBoot::Reply dspAuth) {
        if (gen != generation || stage != Stage::Prepared) return false;
        stage = Stage::Retired;
        if (dspAuth != AdspBoot::Accepted) {
            report_.last = Result::Denied;
            return false;
        }
        since = lastMs = hooks.nowMs(hooks.context);
        waits = 0;
        if (!sample(true)) return false;
        stage = Stage::Starting;
        return true;
    }

    // One live service transaction, never the cold pre-PAS layout check.
    // Bind only on a real low slave sample. Once bound, the adapter checks
    // the same Ready edge and owns cursor continuity through each publication.
    bool checkGlink(uint64_t gen, bool binding) {
        if (gen != generation || (stage != Stage::Starting && stage != Stage::Online) ||
            (binding && stage != Stage::Starting)) return false;
        if (!sample(stage == Stage::Starting)) {
            stage = Stage::Retired;
            return false;
        }
        if (report_.last != Result::Ok || !lifecycle().baseline || lifecycle().fault()) return false;
        if (binding) return !(report_.event.value & (Smp2p::Ready | Smp2p::Handover));
        if (lifecycle().ready) stage = Stage::Online;
        return true;
    }

    // A cold GLINK client needs the low 443 sample before ready() can
    // advance this endpoint to Online. Keep the PAS deadline and the
    // original SMEM mapping. Never wait through a first high sample.
    template<class Live>
    bool waitGlink(uint64_t gen, volatile uint32_t *view, Live live) {
        if (gen != generation || stage != Stage::Starting || view != memory) return false;
        while (live() && healthy(true)) {
            if (report_.last == Result::Ok)
                return lifecycle().baseline && !lifecycle().fault() &&
                       !(report_.event.value & (Smp2p::Ready | Smp2p::Handover));
            if (report_.last != Result::Waiting && report_.last != Result::Busy) break;
            if (!delay() || !live() || !sample(true)) break;
        }
        return false;
    }

    // First service waits for Ready. Later calls poll once for Handover or
    // loss of continuity. Never return a cached success on lock contention.
    AdspBoot::Peer ready(uint64_t gen) {
        if (gen != generation || (stage != Stage::Starting && stage != Stage::Online)) return AdspBoot::Fault;
        const bool starting = stage == Stage::Starting;
        do {
            if (!sample(starting)) break;
            if (report_.last == Result::Ok && lifecycle().ready) {
                stage = Stage::Online;
                return lifecycle().handover ? AdspBoot::HandedOver : AdspBoot::Started;
            }
            if (!starting) return AdspBoot::Waiting;
        } while (delay());
        stage = Stage::Retired;
        return AdspBoot::Fault;
    }

    // RequestStop requires prior GLINK retirement. Attempt an authorized
    // clear even after timeout or peer fault, never after losing the binding.
    bool stop(uint64_t gen) {
        if (gen != generation || stage != Stage::Online) return false;
        stage = Stage::Retired;
        if (!healthy(false)) return false;
        since = lastMs;
        waits = 0;
        const bool ack = waitStop();
        if (!endpoint.stopping()) return false;
        do {
            const auto rc = clear(gen);
            if (!healthy(true)) return false;
            if (rc != Result::Busy)
                return ack && rc == Result::Ok && lifecycle().cleared && lifecycle().stopAck && !lifecycle().fault();
        } while (delay());
        return false;
    }

    // One cleanup attempt for an owned request left busy. Never credit ACK
    // here or reopen a failed stop. The caller bounds any further retries.
    Result clear(uint64_t gen) {
        if (gen != generation || !endpoint.stopping()) return Result::Stale;
        report_.clear = endpoint.setStop(gen, false);
        return report_.clear;
    }
    void disconnect(uint64_t gen) {
        if (gen != generation || !hooks.allows) return;
        endpoint.disconnect(gen);
        hooks = {};
        stage = Stage::Idle;
    }
    const Endpoint::Lifecycle &lifecycle() const { return endpoint.lifecycle(); }
    const Report &report() const { return report_; }
};
} // namespace nx769j_power
