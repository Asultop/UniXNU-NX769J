// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exclusive AP/ADSP endpoint after the trusted FULL_ADSP handoff.
#include <IOKit/IOLib.h>
#include <mach/vm_prot.h>
#include <kern/cpu_data.h>
#include <kern/clock.h>
#include "PilService.h"
#include "GlinkHandoff.h"
#include "Smp2pBoot.h"
#include "../adsp/AopLink.h"
#include "../Nx769jBatteryTransport.h"

extern "C" vm_offset_t ml_io_map_with_prot(vm_offset_t, vm_size_t, vm_prot_t);

namespace {
using namespace nx769j_power;
using Action = GlinkHandoff::Action;
using Step = GlinkHandoff::Step;

enum Phase : unsigned { Unused, Starting, Online, Polling, Retired };
constexpr unsigned Burst = 16, RefreshMs = 2000, ChangeMs = 1000;
constexpr unsigned ApToken = 1, MutexIndex = 3;

static void barrier() {
#if defined(__aarch64__) || defined(__arm64__)
    __asm__ volatile("dsb sy" ::: "memory");
#else
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
}

static volatile uint32_t *mapWindow(uint64_t address, uint32_t bytes) {
    return reinterpret_cast<volatile uint32_t *>(
        ml_io_map_with_prot(address, bytes, VM_PROT_READ | VM_PROT_WRITE));
}

struct Service {
    unsigned phase, rejected;
    uint64_t generation, lastMs, cycleMs, completedMs;
    bool held, pendingRefresh, changed, opened, querying;
    volatile uint32_t *smem, *mutex, *ipcc;
    GlinkHandoff link;

    bool enter(unsigned expected, unsigned next) {
        return __atomic_compare_exchange_n(&phase, &expected, next, false,
                                           __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    }

    bool finish(unsigned next, bool published) {
        __atomic_store_n(&phase, next, __ATOMIC_RELEASE);
        return published;
    }

    bool retire(const char *reason) {
        link.disconnect(generation);
        printf("NX769J BATT PIL retired gen=%llu reason=%s\n",
               static_cast<unsigned long long>(generation), reason);
        return finish(Retired, false);
    }

    uint32_t token() const {
        const uint32_t value = *mutex;
        barrier();
        return value;
    }

    static bool allows(void *ctx, uint64_t gen, Action action) {
        auto &s = *static_cast<Service *>(ctx);
        const unsigned phase = __atomic_load_n(&s.phase, __ATOMIC_ACQUIRE);
        return gen && gen == s.generation &&
               ((action == Action::Prepare && phase == Starting) ||
                (action == Action::Service && (phase == Starting || phase == Polling))) &&
               (!s.held || s.token() == ApToken);
    }

    static bool lock(void *ctx, uint32_t index) {
        auto &s = *static_cast<Service *>(ctx);
        if (index != MutexIndex || s.held) return false;
        for (unsigned n = 0; n < 16; ++n) {
            disable_preemption();
            uint32_t value = s.token();
            if (!value) {
                *s.mutex = ApToken;
                barrier();
                value = s.token();
                if (value == ApToken) {
                    s.held = true;
                    return true;
                }
            }
            enable_preemption();
            // Another AP holder violates the exclusive grant.
            if (value == ApToken || value == UINT32_MAX) return false;
            IODelay(10);
        }
        return false;
    }

    static bool unlock(void *ctx, uint32_t index) {
        auto &s = *static_cast<Service *>(ctx);
        if (!s.held) return false;
        bool ok = index == MutexIndex && s.token() == ApToken;
        if (ok) {
            barrier();
            *s.mutex = 0;
            barrier();
            ok = smemMutexReleased(s.token());
        }
        s.held = false;
        enable_preemption();
        return ok;
    }

    static bool ring(void *ctx, uint32_t client, uint32_t signal) {
        auto &s = *static_cast<Service *>(ctx);
        if (s.held || client != 3 || (signal != 0 && signal != 2) ||
            !allows(ctx, s.generation, signal == 2 ? Action::Prepare : Action::Service)) return false;
        barrier();
        s.ipcc[AopLink::Send / 4] = (client << 16) | signal;
        barrier();
        return true;
    }

    bool start(const NX769J_CHARGER_PROOF *proof) {
        if (!enter(Unused, Starting)) return false;
        if (!proof || proof->Magic != NX769J_CHARGER_MAGIC || !proof->Revision ||
            !proof->Generation || proof->Slot != 'a') return retire("proof");
        generation = proof->Generation;
        smem = mapWindow(SmemBase, SmemSize);
        mutex = mapWindow(Smp2pBoot<Service>::Address, 0x1000);
        ipcc = mapWindow(AopLink::Ipcc, 0x1000);
        if (!smem || !mutex || !ipcc) return retire("map");
        const GlinkHandoff::Owner owner{smem, SmemBase, SmemSize, this, allows, lock, unlock, ring};
        if (!link.bind(generation, owner, *proof)) return retire("bind");

        // Wake the DSP immediately. Do not wait for the next battery tick
        // to send VERSION or skip a low-to-Ready transition during startup.
        AbsoluteTime now;
        uint64_t nanoseconds = 0;
        clock_get_uptime(&now);
        absolutetime_to_nanoseconds(now, &nanoseconds);
        cycleMs = lastMs = nanoseconds / 1000000;
        Battmgr::Result event;
        if (link.service({generation, lastMs}, event) != Step::Progress) return retire("version");
        printf("NX769J BATT PIL bound gen=%llu version=1\n",
               static_cast<unsigned long long>(generation));
        return finish(Online, true);
    }

    bool sample(void *out, unsigned size, uint64_t nowMs) {
        if (!out || size != sizeof(nx769j_battery_state) ||
            (reinterpret_cast<uintptr_t>(out) % alignof(nx769j_battery_state)) ||
            !enter(Online, Polling)) return false;
        if (nowMs < lastMs) return retire("clock");
        // An open channel can stop granting intents before a GET is issued.
        // Bound that wait independently of Battmgr's per-request deadline.
        if (nowMs - lastMs > Battmgr::FreshMs ||
            (!pendingRefresh && nowMs - cycleMs > Battmgr::FreshMs))
            return retire("stale");
        lastMs = nowMs;
        if (pendingRefresh && nowMs - completedMs >= (changed ? ChangeMs : RefreshMs)) {
            if (!link.refresh(generation)) return retire("refresh");
            cycleMs = nowMs;
            pendingRefresh = changed = false;
        }
        // Service RX and notifications between queries. Only Done can
        // publish a sample, even when the last one is still fresh.
        // Reserve a full response window plus scheduling slack. Slow optional
        // adapter queries must not exhaust the entire authenticated cycle.
        constexpr auto cutoff = Battmgr::FreshMs - Battmgr::TimeoutMs - 1000;
        for (unsigned i = 0; i < Burst; ++i) {
            const GlinkHandoff::Stamp stamp{generation, nowMs, querying && nowMs - cycleMs >= cutoff};
            Battmgr::Result event;
            const Step step = link.service(stamp, event);
            if (step == Step::Stale || step == Step::Reconnect || step == Step::Corrupt)
                return retire("link");
            // The first channel negotiation, intent grant and notification
            // exchange precede the first sample. Bound each phase separately.
            if (!opened && link.up()) {
                opened = true;
                printf("NX769J BATT PIL channel gen=%llu open_ms=%llu\n",
                       static_cast<unsigned long long>(generation),
                       static_cast<unsigned long long>(nowMs - cycleMs));
                cycleMs = nowMs;
            }
            if (!querying && link.queriesStarted()) {
                querying = true;
                printf("NX769J BATT PIL first GET gen=%llu wait_ms=%llu\n",
                       static_cast<unsigned long long>(generation),
                       static_cast<unsigned long long>(nowMs - cycleMs));
                cycleMs = nowMs;
            }
            // Notifications are change hints only. Coalesce repeated hints
            // and finish any outstanding request before another full cycle.
            if (event == Battmgr::Result::Notification && querying) changed = true;
            if (event == Battmgr::Result::Done) {
                const auto *sample = link.fresh(stamp);
                nx769j_battery_state state{};
                if (!link.up()) return retire("sample");
                completedMs = nowMs;
                pendingRefresh = true;
                // A complete GET sequence may contain a rejected property.
                // Retry a whole cycle without returning the preceding sample.
                if (!sample || !batteryStateFromSample(*sample, nowMs, state)) {
                    if (++rejected == 1 || rejected % 15 == 0)
                        printf("NX769J BATT PIL incomplete cycles=%u\n", rejected);
                    return finish(Online, false);
                }
                *static_cast<nx769j_battery_state *>(out) = state;
                return finish(Online, true);
            }
            if (step != Step::Progress) break;
        }
        return finish(Online, false);
    }
};

Service service{};
} // namespace

extern "C" bool nx769j_pil_service_start(const NX769J_CHARGER_PROOF *proof) {
    return service.start(proof);
}

extern "C" bool nx769j_pil_service_sample(void *out, unsigned size, uint64_t nowMs) {
    return service.sample(out, size, nowMs);
}
