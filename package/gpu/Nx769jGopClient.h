// SPDX-License-Identifier: BSD-2-Clause-Patent
// The R272 presenter owns a single AGX connection for the lifetime of its worker.
#pragma once
#include <stdint.h>

namespace nx769j_handoff {
// A successful close stops new calls. Exactly the last outstanding call
// or the closing thread reports termination, outside the GPU lock.
struct Calls {
    static constexpr uint32_t Closed = 1u << 31;
    uint32_t state = 0;

    bool enter() {
        uint32_t old = __atomic_load_n(&state, __ATOMIC_ACQUIRE);
        while (old < Closed - 1) {
            if (__atomic_compare_exchange_n(&state, &old, old + 1, false,
                                            __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return true;
        }
        return false;
    }
    bool leave() { return __atomic_fetch_sub(&state, 1u, __ATOMIC_ACQ_REL) == Closed + 1; }
    bool close() { return !__atomic_fetch_or(&state, Closed, __ATOMIC_ACQ_REL); }
};

// The display never dereferences this identity. Closing the bound client
// makes the channel terminal even if an allocator later reuses its address.
struct Owner {
    const void *client = nullptr;
    bool ended = false;
    bool admit(const void *caller, bool wait) {
        if (!caller || closed()) return false;
        const void *bound = __atomic_load_n(&client, __ATOMIC_ACQUIRE);
        if (!bound && wait && __atomic_compare_exchange_n(&client, &bound, caller, false,
                                                          __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
            bound = caller;
        return (!bound || bound == caller) && !closed();
    }
    bool close(const void *caller) {
        return caller && __atomic_load_n(&client, __ATOMIC_ACQUIRE) == caller &&
               !__atomic_exchange_n(&ended, true, __ATOMIC_ACQ_REL);
    }
    bool closed() const { return __atomic_load_n(&ended, __ATOMIC_ACQUIRE); }
};
}
