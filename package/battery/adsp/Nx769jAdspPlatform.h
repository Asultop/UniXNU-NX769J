// SPDX-License-Identifier: BSD-2-Clause-Patent
// Composition layer between AdspBoot and a concrete NX769J hardware backend.
// The backend retains the mappings and grants. Only LoadPort publishes
// the bounded AOSS message for this launch.
#pragma once
#include "Nx769jAdspMemory.h"
#include "AdspPas.h"
#include "AdspSupply.h"
#include "../transport/Smp2pBoot.h"
#include "../transport/PeerService.h"

namespace nx769j_power {
template<class Hardware>
class Nx769jAdspPlatform {
    using Endpoint = Smp2pBoot<typename Hardware::Bus>;
    enum class Phase { Cold, Prepared, Raised, Published, Active, Drained, Releasing, Closed };
public:
    Nx769jAdspPlatform(Hardware &hardware, AdspSupplyProvider provider)
        : h(hardware), power(provider) {}
    Nx769jAdspPlatform(const Nx769jAdspPlatform &) = delete;
    Nx769jAdspPlatform &operator=(const Nx769jAdspPlatform &) = delete;

    // One serialized launch. Keep the original grant through handover
    // and stop. A new live owner cannot complete an older operation.
    bool coldOwner() {
        if (owner && !held()) return false;
        auto &candidate = h.ownership();
        const auto epoch = candidate.generation();
        if (!epoch || !candidate.cold()) {
            // A prior binding can lose its grant during the cold checks.
            // Distinguish that from a live peer that is no longer cold.
            if (owner) (void)held();
            return false;
        }
        if (!owner) {
            owner = &candidate;
            generation = epoch;
        }
        return held();
    }
    bool supply() {
        if (!held() || !power.read || !power.nowMs || (power.owner && power.owner != owner)) return false;
        AdspSupplyProvider::Sample sample{};
        const bool read = power.read(power.context, sample);
        if (!held() || !read || !sample.coherent ||
            sample.generation != generation || !sample.sampledMs ||
            sample.cellMv <= 3600 || sample.cellMv > 4650) return false;
        // Match the Resident Q6 voltage and freshness bounds. A read can
        // overlap revocation, so check the grant again before returning.
        const uint64_t now = power.nowMs(power.context);
        return held() && now >= sample.sampledMs && now - sample.sampledMs < AdspSupplyProvider::FreshMs;
    }
    bool bandwidth() { return guarded([&] { return h.bandwidth(); }); }
    bool rprocBandwidth() { return guarded([&] { return h.rprocBandwidth(); }); }
    bool dropScm() { return guarded([&] { return h.dropScm(); }); }

    // Optional one-cycle PMIC client. The caller pins a fresh service off
    // the kernel stack and grants exclusive use of the AP GLINK endpoint.
    // Call once after coldOwner() and before Q6 preparation. Registration
    // neither binds a queue nor permits a hardware operation.
    bool armBattery(PeerService &peer, const PeerService::Owner &grant) {
        if (battery || phase != Phase::Cold || !held() || peer.result() != PeerService::Result::Idle ||
            !grant.owns || !grant.doorbell || !SmemWindow{grant.smem, grant.bytes}.valid() ||
            reinterpret_cast<uintptr_t>(grant.smem) > UINTPTR_MAX - (SmemSize - 1)) return false;
        battery = &peer;
        batteryOwner = grant;
        return true;
    }

    // Single launch worker. Keep polling during late RX allocation and
    // negotiation. Only the final, revalidated GET cycle returns a sample.
    PeerService::Result pollBattery(Battmgr::Sample &sample) {
        using Result = PeerService::Result;
        sample = {};
        AdspLoadState::Guard guard(requesting);
        if (!guard.entered || !battery || phase != Phase::Active || !batteryStarted)
            return Result::Denied;
        if (!battery->active()) return Result::Stale;
        if (batteryLive() && endpoint->lifecycle().ready) {
            const auto result = battery->poll({generation, aop->nowMs()}, sample);
            if (result != Result::Sample || batteryLive()) return result;
            sample = {};
        }
        battery->disconnect(generation);
        return Result::Denied;
    }
    // The AP may publish item 429 before authentication. Pin that exact
    // endpoint and require its independent Prepare grant through recheck.
    bool prepareQ6() {
        if (phase != Phase::Cold || !held()) return false;
        phase = Phase::Closed;
        endpoint = &h.endpoint();
        if (!guarded([&] { return h.prepareQ6(generation); })) return false;
        // Pin the AP mailbox and IPCC mappings used to establish QMP.
        // A successful channel handshake alone grants no message access.
        aop = &h.aop();
        box = aop->ram;
        sender = aop->sender;
        if (!box || !sender || (reinterpret_cast<uintptr_t>(box) & 3) ||
            (reinterpret_cast<uintptr_t>(sender) & 3) || !held()) return false;
        phase = Phase::Prepared;
        return true;
    }
    bool request(bool on) {
        AdspLoadState::Guard guard(requesting);
        if (!guard.entered) return false;
        if (phase != (on ? Phase::Prepared : Phase::Releasing) ||
            load.phase != (on ? AdspLoadState::Initial : AdspLoadState::Active) || !held()) return false;
        // Revalidate item 429 and the inherited idle queues under mutex 3.
        // Release that mutex before staging a word or waiting for AOP.
        trackingAop = true;
        if (!held() || (on && endpoint->recheck(generation) != Endpoint::Result::Ok)) {
            revoked = true;
            return false;
        }
        LoadPort port{*this};
        if (load.send(port, on) != AdspLoadState::Ack || !port.sent || !port.valid()) {
            // A length store can reach the peer even when its readback
            // fails. Keep the original grants and metadata for recovery.
            revoked = true;
            return false;
        }
        if (!on) {
            trackingAop = false;
            phase = Phase::Closed;
        }
        return true;
    }
    bool raise() {
        if (inRequest() || phase != Phase::Prepared || load.phase != AdspLoadState::Active ||
            !supply() || !guarded([&] { return h.raise(); })) return false;
        phase = Phase::Raised;
        return true;
    }
    bool publish() {
        if (phase != Phase::Raised) return false;
        phase = Phase::Closed;
        if (!guarded([&] { return h.publish(); })) return false;
        phase = Phase::Published;
        return true;
    }
    AdspBoot::Peer service() {
        AdspLoadState::Guard guard(requesting);
        if (!guard.entered || phase != Phase::Active) return AdspBoot::Fault;
        if (!held() || (battery && !batteryStarted && !bindBattery())) return peerFault();
        const auto peer = h.service(generation);
        // Waiting for Ready can sleep. Recheck both grants before exposing
        // an authenticated endpoint to the polling worker.
        if (peer == AdspBoot::Fault || !held() || (battery && battery->active() && !batteryLive()))
            return peerFault();
        if (battery && peer != AdspBoot::Waiting &&
            (!endpoint->lifecycle().ready || endpoint->lifecycle().fault() ||
             (peer == AdspBoot::HandedOver && !endpoint->lifecycle().handover))) return peerFault();
        return peer;
    }
    bool releaseProxies() { return guarded([&] { return h.releaseProxies(); }); }
    bool retirePeer() {
        if (inRequest() || phase != Phase::Active) return false;
        phase = Phase::Closed;
        if (batteryStarted) battery->disconnect(generation);
        if (!guarded([&] { return h.retirePeer(); })) return false;
        phase = Phase::Drained;
        return true;
    }
    bool stopPeer() {
        if (phase != Phase::Drained) return false;
        phase = Phase::Closed;
        return guarded([&] { return h.stopPeer(); });
    }

    AdspBoot::Reply pas(AdspBoot::Op op, unsigned id, uint64_t a = 0, uint64_t b = 0) {
        if (inRequest() || !held()) return AdspBoot::Unknown;
        if (op == AdspBoot::Auth && id == AdspBoot::Dtb && phase != Phase::Raised) return AdspBoot::Unknown;
        if (op == AdspBoot::Shutdown && (phase == Phase::Active || phase == Phase::Drained))
            return AdspBoot::Unknown;
        const bool dspAuth = op == AdspBoot::Auth && id == AdspBoot::Dsp;
        if (dspAuth) {
            if (phase != Phase::Published) return AdspBoot::Unknown;
            phase = Phase::Closed;
            const auto check = endpoint->recheck(generation);
            // The previous supply check preceded publication and mutex 3.
            if (!held() || check != Endpoint::Result::Ok || !supply()) return AdspBoot::Unknown;
        }
        const auto result = AdspPas::call(h.scm(), op, id, a, b);
        // Loss during an exchange leaves metadata and votes pinned.
        if (!held()) return AdspBoot::Unknown;
        if (op == AdspBoot::Shutdown && id == AdspBoot::Dtb && result == AdspBoot::Accepted &&
            load.phase == AdspLoadState::Active) phase = Phase::Releasing;
        if (dspAuth) {
            // Only begin() may take the first slave sample. It also retires
            // the prepared endpoint for a rejected or uncertain PAS reply.
            const bool started = endpoint->begin(generation, result);
            if (!held()) return AdspBoot::Unknown;
            if (result == AdspBoot::Accepted && started) phase = Phase::Active;
            // Preserve an accepted reset even when the edge fails. AdspBoot
            // must retain the running DSP's metadata and votes on NoReady.
        }
        return result;
    }

    bool place(unsigned id, uint32_t address, const uint8_t *source, uint32_t count) {
        return guarded([&] {
            // Pass the original grant through both mapping lifetimes. A
            // separate live owner with the same epoch cannot authorize RAM.
            struct Call {
                Nx769jAdspPlatform &platform;
                const AdspOwnership *owner;
                uint64_t generation;
                bool operator()() const {
                    return platform.held() && owner == platform.owner &&
                           generation == platform.generation;
                }
            };
            return h.memory().place(id, address, source, count, Call{*this, owner, generation});
        });
    }

private:
    Hardware &h;
    const AdspSupplyProvider power;
    const AdspOwnership *owner = nullptr;
    Endpoint *endpoint = nullptr;
    typename Hardware::Bus *aop = nullptr;
    volatile uint32_t *box = nullptr, *sender = nullptr;
    AdspLoadState load{};
    unsigned requesting = 0;
    bool inRequest() const { return __atomic_load_n(&requesting,__ATOMIC_ACQUIRE) != 0; }
    Phase phase = Phase::Cold;
    uint64_t generation = 0;
    bool revoked = false, trackingAop = false;
    PeerService *battery = nullptr;
    PeerService::Owner batteryOwner{};
    bool batteryStarted = false;

    AdspBoot::Peer peerFault() {
        if (batteryStarted) battery->disconnect(generation);
        phase = Phase::Closed;
        return AdspBoot::Fault;
    }
    bool batteryLive() {
        return phase == Phase::Active && supply() &&
               batteryOwner.owns(batteryOwner.context, generation) && held();
    }
    bool bindBattery() {
        if (!endpoint->waitGlink(generation, batteryOwner.smem, [this] { return batteryLive(); }))
            return false;
        PeerService::Owner owner{batteryOwner.smem, batteryOwner.bytes, this,
            [](void *ctx, uint64_t gen) {
                auto &p = *static_cast<Nx769jAdspPlatform *>(ctx);
                return gen == p.generation && p.batteryLive() &&
                       p.endpoint->checkGlink(gen, !p.battery->bound()) && p.batteryLive();
            },
            [](void *ctx, uint32_t client, uint32_t signal) {
                auto &p = *static_cast<Nx769jAdspPlatform *>(ctx);
                const auto &o = p.batteryOwner;
                return client == 3 && !signal && p.batteryLive() &&
                       o.doorbell(o.context, client, signal) && p.batteryLive();
            }};
        if (!battery->begin({generation, aop->nowMs()}, owner)) return false;
        batteryStarted = true;
        return battery->bound() && batteryLive();
    }

    // The backend must attest a fresh channel ACK and continuous,
    // exclusive AP mailbox ownership for this launch generation.
    bool ownedMailbox() {
        return aop && h.ownsAop(generation) && &h.aop() == aop &&
            aop->ram == box && aop->sender == sender;
    }

    // Only AdspLoadState can stage its 16 words and publish their length.
    // Never clear a peer-owned word or assume delivery from the doorbell.
    struct LoadPort {
        Nx769jAdspPlatform &p;
        static constexpr unsigned TimeoutMs = 100;
        uint64_t start = 0, last = 0;
        bool sent = false, lost = false;

        bool fail() { lost = true; return false; }
        AdspLoadState::Endpoint mailbox() {
            if (lost || !p.held()) return {};
            // LoadPort is transient. The underlying bus and both pinned
            // mappings must be the same on ON and OFF.
            return {p.aop,p.box,p.sender,p.generation};
        }
        bool valid() {
            if (lost || !p.supply()) return fail();
            const uint64_t now = p.aop->nowMs();
            if (!start) start = now;
            if (!now || now < last || now - start >= TimeoutMs || !p.held()) return fail();
            last = now;
            return true;
        }
        bool open() { return valid() && p.aop->open() && valid(); }
        uint32_t read(unsigned offset) {
            return !lost && p.held() ? p.aop->read(offset) : UINT32_MAX;
        }
        void writeBox(unsigned offset, uint32_t value) {
            if (sent || (offset & 3) || offset < AdspLoadState::Box ||
                offset > AdspLoadState::Box + AdspLoadState::Bytes || !open()) {
                lost = true;
                return;
            }
            p.box[offset / 4] = value;
#if defined(__aarch64__) || defined(__arm64__)
            __asm__ volatile("dsb sy" ::: "memory");
#else
            __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
        }
        AdspLoadState::Receipt messageKick(AdspLoadState::Receipt request) {
            if (sent || !valid()) return {};
            // The channel-open flag cannot acknowledge a later message.
            // The hardware owner returns a receipt only after its IPCC store.
            const auto receipt = p.h.kickAop(request);
            if (receipt.generation != request.generation || receipt.action != request.action || !valid())
                return {};
            sent = true;
            return receipt;
        }
        bool wait(unsigned step) { return sent && valid() && p.aop->wait(step) && valid(); }
    };

    bool held() {
        if (!owner || revoked) return false;
        auto &current = h.ownership();
        if (&current == owner && current.generation() == generation && current.live() &&
            (!endpoint || &h.endpoint() == endpoint) &&
            (!trackingAop || (ownedMailbox() && current.live())) &&
            &h.ownership() == owner && current.generation() == generation) return true;
        revoked = true;
        return false;
    }

    template<class Operation>
    bool guarded(Operation operation) {
        if (inRequest() || !held()) return false;
        const bool ok = operation();
        return held() && ok;
    }
};
} // namespace nx769j_power
