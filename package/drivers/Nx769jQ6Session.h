// SPDX-License-Identifier: BSD-2-Clause-Patent
// Single-use AP endpoint. Its only permitted exchange is QMP link-up and the
// SMP2P master declaration. Voting, PAS and the GLINK data path are separate.
#pragma once
#include "../battery/adsp/AdspLoadState.h"
#include "../battery/adsp/AopLink.h"
#include "../battery/adsp/AdspSupply.h"
#include "../battery/adsp/Drv2.h"
#include "../battery/transport/Smp2pBoot.h"
#include "../cpu/ResidentSmp.h"
#include "Nx769jResident.h"

namespace nx_q6 {
// CPU2 starts XNU, CPU1 retains CDC. A request to power off physical CPU0
// does not demonstrate that XNU later started that CPU. Check both samples
// against the seven-core Resident mapping and require fresh timer activity.
// This observation conveys no permission to use AOSS, DRV2 or DSP memory.
struct Cpu0Sample {
    static constexpr unsigned slot=0;
    static_assert(nx_resident_smp::physical[slot]==0);
    uint64_t base=0, span=0;
    uint32_t boot=0, target=0, seen=0, step=0, fail=0, timer=0, ready=0;
    int32_t psci=0;
    bool resident=false;

    void record(const nx_resident_smp::Snapshot &s, const nx_resident_page &p, bool smp) {
        boot=s.boot;
        target=s.target[slot];
        seen=s.seen[slot];
        step=s.step[slot];
        fail=s.fail[slot];
        psci=s.psci[slot];
        timer=s.timer[slot];
        ready=nx_resident_smp::ready(s);
        base=p.base;
        span=p.span;
        resident=smp && p.magic==NX_SERVICE_MAGIC && p.version==1 && p.size==sizeof(p) &&
            base && span && span<=UINT64_MAX-base && p.online==2 && p.cpu0_release_requested==1 &&
            !p.cpu0_off_failed && p.display_ack==1 && !p.request && !p.answer &&
            !__atomic_load_n(&p.stop,__ATOMIC_ACQUIRE);
    }
    bool active() const {
        return resident && (boot&0xffffff)==0x200 && ready==nx_resident_smp::all;
    }
    bool progressed(const Cpu0Sample &prior) const {
        return active() && prior.active() && prior.base==base && prior.span==span &&
            prior.boot==boot && prior.seen==seen && timer>prior.timer;
    }
};

struct Supply {
    unsigned good = 0;
    uint64_t previous = 0, qualified = 0;
    nx769j_power::AdspSupplyCache observations;
    bool consumed = false;
    bool observe(unsigned mv, bool coherent, uint64_t sampledMs, uint64_t nowMs) {
        const uint64_t sample = observations.record(mv,coherent,sampledMs,nowMs);
        // Continue updating the cache after preparation. Later readings
        // cannot restart the endpoint or renew its eighth observation.
        if (consumed) return false;
        if (!sample) {
            good = 0;
            previous = 0;
            return false;
        }
        if (previous && (sampledMs-previous < 4000 || sampledMs-previous > 8500))
            good = 0;
        previous = sampledMs;
        if (++good != 8) return false;
        consumed = true;
        __atomic_store_n(&qualified,sample,__ATOMIC_RELEASE);
        return true;
    }
    bool ready(uint64_t nowMs) const {
        const uint64_t sample = __atomic_load_n(&qualified,__ATOMIC_ACQUIRE);
        return nx769j_power::AdspSupplyCache::fresh(sample,nowMs) && observations.snapshot() == sample;
    }
};

// A cold owner can enroll its own reader. No generation is inferred from
// the CDC connection, the Q6 endpoint or the power source publication.
nx769j_power::AdspSupplyProvider bindSupply(nx769j_power::AdspSupplyReader &,
                                            const nx769j_power::AdspOwnership &);

enum class Status : unsigned { Idle, Refused, Changed, Link, Binding, Verify, Prepared, Retired, Busy };
enum class Close : unsigned { Verified, Unverified, Retained, Lost, Stale };
template<class Bus>
class Session {
    using Link = nx769j_power::AopLink;
    using Mail = nx769j_power::Aoss;
    using Boot = nx769j_power::Smp2pBoot<Bus>;
    using Action = typename Boot::Action;
    using Result = typename Boot::Result;
    Bus &bus;
    Boot boot;
    nx769j_power::Drv2::Preparation reservation;
    nx769j_power::AdspLoadState::Endpoint mailbox{};
    uint64_t generation = 0;
    bool granted = false, revoked = false, kicked = false;
    // Pin the two mappings to this preparation. A later mapping or a
    // restored pointer cannot complete an exchange after observed loss.
    bool pinned() {
        if (!mailbox.matches({&bus,bus.ram,bus.sender,generation})) revoked = true;
        return !revoked;
    }
    bool live() {
        if (!reservation.owned() || !pinned()) return false;
        const bool ok = bus.live();
        return reservation.owned() && pinned() && ok;
    }

    // AopLink counts attempts. Accept only the local AP channel store and
    // its own 0/0 doorbell. An immediate reply after that store is valid.
    friend Link;
    uint32_t read(unsigned at) { return pinned() ? bus.read(at) : UINT32_MAX; }
    bool mapSender() { return pinned() && bus.mapSender() && pinned(); }
    void openChannel() {
        if (!bus.openChannel([this] { return pinned(); })) revoked = true;
    }
    void kick() {
        // Inspect after the clock and observer callbacks, just before IPCC.
        kicked = bus.kick([this] {
            Mail before{};
            return before.inspect([this](unsigned at) { return read(at); }) == Mail::Closed &&
                   Link::idle(before) && before.channel == Mail::Up && before.ack == Link::Down && pinned();
        });
        if (!kicked) revoked = true;
    }
    bool wait(unsigned step) { return kicked && pinned() && bus.wait(step); }
    static uint64_t now(void *ctx) { return static_cast<Session *>(ctx)->bus.nowMs(); }
    static void sleep(void *ctx, unsigned ms) { static_cast<Session *>(ctx)->bus.sleepMs(ms); }
    static bool allowed(void *ctx, uint64_t gen, Action action) {
        auto *p = static_cast<Session *>(ctx);
        return action == Action::Prepare && gen == p->generation && p->granted && p->live();
    }
    Status retire(Status reason) {
        granted = false;
        if (generation) boot.disconnect(generation);
        return status = reason;
    }
public:
    Link link{};
    typename Link::Result result = Link::Rejected;
    Status status = Status::Idle;
    Result prepared = Result::Stale, checked = Result::Stale;
    Mail finalMail{};
    Mail::Status finalState = Mail::Invalid;
    bool finalObserved = false;
    constexpr Session(Bus &b, nx769j_power::Drv2 &ap) : bus(b), boot(b, nullptr), reservation(ap) {}
    const Boot &endpoint() const { return boot; }
    // Identifies the local preparation only. Check supply and CDC separately.
    uint64_t observationStamp() {
        return status == Status::Prepared && granted && reservation.owned() && pinned() ? generation : 0;
    }

    Status prepare(uint64_t stamp, volatile uint32_t *smem) {
        if (status != Status::Idle) return Status::Retired;
        if (!stamp || !reservation.acquire()) return status = Status::Busy;
        generation = stamp;
        mailbox = {&bus,bus.ram,bus.sender,stamp};
        status = Status::Refused;
        if (!mailbox.valid() || bus.notified || !reservation.touchReady() ||
            !live() || !Boot::coldLayout(smem)) return status;
        Mail initial{};
        auto state = initial.inspect([this](unsigned at) {return read(at);});
        if (state != Mail::Closed || initial.channel != Link::Down || initial.ack != Link::Down ||
            !Link::idle(initial) || !live() || !Boot::coldLayout(smem)) return status;
        if (!boot.attach(smem)) return retire(Status::Changed);
        result = link.connect(*this, initial);
        link.kicks = unsigned(kicked);
        if (result != Link::Confirmed || !kicked || !live() || !boot.coldReady())
            return retire(Status::Link);
        granted = true;
        prepared = boot.prepare(generation, {this, allowed, now, sleep, nullptr});
        if (prepared != Result::Ok || !boot.notified || !bus.notified) return retire(Status::Binding);
        checked = boot.recheck(generation);
        if (checked != Result::Ok || !live()) return retire(Status::Verify);
        return status = Status::Prepared;
    }

    // One launch worker owns this object. An uncertain handoff is terminal.
    bool verify() {
        if (status != Status::Prepared) return false;
        checked = boot.recheck(generation);
        if (checked == Result::Ok && live()) return true;
        retire(Status::Verify);
        return false;
    }

    // Consume the preparation once. Preserve an uncertain TCS transaction.
    // The final idle mailbox observation carries no launch or vote authority.
    Close close(uint64_t stamp, bool outstanding) {
        if (!generation || stamp != generation || status == Status::Retired) return Close::Stale;
        const bool rechecked = !outstanding && verify();
        bool verified = false;
        // A pending mailbox can itself deny the endpoint recheck. Report
        // its state if the AP reservation and observation gates still hold.
        if (!outstanding && result == Link::Confirmed && kicked && live()) {
            finalObserved = true;
            finalState = finalMail.inspect([this](unsigned at) { return read(at); });
            verified = live() && rechecked && finalState == Mail::Open && Link::idle(finalMail);
        }
        retire(Status::Retired);
        if (!reservation.owned()) return Close::Lost;
        if (outstanding) return Close::Retained;
        if (!reservation.release()) return Close::Lost;
        return verified ? Close::Verified : Close::Unverified;
    }
};
}
