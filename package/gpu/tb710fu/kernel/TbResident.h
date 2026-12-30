// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

// Resident is the sole hardware owner. One callback opens a single synchronous
// TB start window. A partial hardware step cannot be replayed after an error.
struct TbResident {
    enum : unsigned { Idle, Reserved, Armed, Running, Finished, Failed };
    unsigned state = Idle;
    uintptr_t owner = 0;
    unsigned reached = 0, target = 0;

    static constexpr unsigned next(unsigned prior) {
        // NX atomically activates the CX rail and clocks, then creates the
        // GMU context. The cold HFI start and GX handshake share one callback.
        return prior == 0 ? 1 : prior == 1 ? 4 : prior == 4 ? 5 :
               prior == 5 ? 7 : prior == 7 ? 8 : prior == 8 ? 9 : 0;
    }
    bool transition(unsigned from, unsigned to) {
        return __atomic_compare_exchange_n(&state, &from, to, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    }
    bool reserve(uintptr_t who, unsigned requested) {
        if (!who || !requested || !transition(Idle, Reserved)) return false;
        if (next(reached) != requested) {
            __atomic_store_n(&state, Idle, __ATOMIC_RELEASE);
            return false;
        }
        target = requested;
        __atomic_store_n(&owner, who, __ATOMIC_RELEASE);
        __atomic_store_n(&state, Armed, __ATOMIC_RELEASE);
        return true;
    }
    bool enter(uintptr_t who) {
        if (!who || __atomic_load_n(&owner, __ATOMIC_ACQUIRE) != who) return false;
        return transition(Armed, Running);
    }
    void finish(bool ok) {
        __atomic_store_n(&state, ok && reached == target ? Finished : Failed, __ATOMIC_RELEASE);
    }
    bool release() {
        if (!transition(Finished, Reserved)) return false;
        __atomic_store_n(&owner, uintptr_t(0), __ATOMIC_RELEASE);
        __atomic_store_n(&state, Idle, __ATOMIC_RELEASE);
        return true;
    }
};

// No release follows an uncertain switch, DMA, retirement or table restore.
template<class Probe> bool tbReleaseProbe(Probe &p) {
    return p.idle() && p.restore() && p.verify() && p.unmap() &&
           p.acquire() && p.readback() && p.destroyVm() && p.release();
}
