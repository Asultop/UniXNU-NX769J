// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J AP clients share TCSR mutex 3. Hardware assigns the same token
// to every AP core. Serialize the whole read/claim/read sequence locally.
#pragma once
#include <stdint.h>
#include <IOKit/IOLib.h>
#include <kern/cpu_data.h>

namespace nx769j_smem {
enum Client : unsigned { Survey = 1, Charger, Modem };
extern unsigned localOwner;

inline bool enter(Client client) {
    unsigned empty = 0;
    disable_preemption();
    if (__atomic_compare_exchange_n(&localOwner, &empty, unsigned(client), false,
                                    __ATOMIC_ACQUIRE, __ATOMIC_RELAXED)) return true;
    enable_preemption();
    return false;
}

inline void leave() {
    __atomic_store_n(&localOwner, 0u, __ATOMIC_RELEASE);
    enable_preemption();
}

// One binding per serialized client. Never re-enter a held binding or
// adopt a token already present before our write. Sleep only outside it.
class Mutex {
    volatile uint32_t *reg = nullptr;
    static void fence() {
#if defined(__aarch64__) || defined(__arm64__)
        __asm__ volatile("dsb sy" ::: "memory");
#else
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
    }
    static uint32_t read(const volatile uint32_t *word) {
        const uint32_t value = *word;
        fence();
        return value;
    }
public:
    static constexpr unsigned Address = 0x1f43000, Index = 3, Token = 1;
    bool active() const { return reg != nullptr; }
    bool held() const { return reg && read(reg) == Token; }
    bool lock(Client client, volatile uint32_t *word) {
        return lock(client, word, [] { return true; });
    }
    template<class Live>
    bool lock(Client client, volatile uint32_t *word, Live live) {
        if (reg || !word) return false;
        // Allow a longer bound for an AP modem allocation than for a
        // contending remote. Never delay with preemption disabled here.
        unsigned remote = 0;
        for (unsigned n = 0; n < 160; ++n) {
            if (enter(client)) {
                if (!live()) {
                    leave();
                    return false;
                }
                uint32_t other = read(word);
                if (!other) {
                    if (!live()) {
                        leave();
                        return false;
                    }
                    *word = Token;
                    fence();
                    other = read(word);
                    if (other == Token) {
                        reg = word;
                        return true;
                    }
                }
                leave();
                if (other == Token || other == UINT32_MAX || ++remote == 16) return false;
            }
            IODelay(10);
        }
        return false;
    }
    bool unlock() {
        if (!reg) return false;
        bool ok = held();
        if (ok) {
            fence();
            *reg = 0;
            fence();
            // A remote holder may have acquired the lock immediately.
            const uint32_t next = read(reg);
            ok = next != Token && next != UINT32_MAX;
        }
        reg = nullptr;
        leave();
        return ok;
    }
};
} // namespace nx769j_smem
