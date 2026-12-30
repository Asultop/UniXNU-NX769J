// SPDX-License-Identifier: BSD-2-Clause-Patent
// Verify the current 4 KiB EL1 mappings immediately before a partial-word load.
// No mapping, remote data access, power request or ownership acquisition here.
#pragma once
#include "Nx769jAdspMemory.h"
#include "Nx769jAdspOwnership.h"

namespace nx769j_power {
class AdspTailMapping {
    const AdspOwnership &owner;
    const uint64_t generation;
    bool failed = false;

    bool reject() { failed = true; return false; }

public:
    // Construct before the launch with its existing owner. The serialized
    // worker retains that object and the IO mapping through the whole visit.
    explicit AdspTailMapping(const AdspOwnership &grant)
        : owner(grant), generation(grant.generation()) {
        if (!generation || !owner.cold() || !live()) failed = true;
    }
    AdspTailMapping(const AdspTailMapping &) = delete;
    AdspTailMapping &operator=(const AdspTailMapping &) = delete;

    bool live() {
        if (failed || owner.generation() != generation || !owner.live() ||
            owner.generation() != generation) return reject();
        return true;
    }

    bool matches(const AdspOwnership *caller, uint64_t epoch) {
        if (caller != &owner || epoch != generation) return reject();
        return live();
    }

    // Require two matching translations for every touched page. The second
    // checks EL1 write permission on placement and read permission on verify.
    // Never carry the result into another mapping, even at a reused VA.
    template<class Translate>
    bool check(uint32_t pa, uintptr_t va, uint32_t bytes, bool writing, Translate &&translate) {
        constexpr uintptr_t mask = 4095;
        if (!live() || !(bytes & 3) || !adspExtent(AdspBoot::Dsp, pa, bytes) ||
            !va || ((va ^ pa) & mask) || va > UINTPTR_MAX - (bytes - 1))
            return reject();
        unsigned pages = 1 + ((pa & mask) + bytes - 1) / 4096;
        for (unsigned i = 0; i < pages; ++i) {
            const uintptr_t at = i ? (va & ~mask) + i * 4096 : va;
            const uint64_t expected = (uint64_t(pa) & ~uint64_t(mask)) + i * 4096;
            if (!live()) return false;
            const uint64_t read = translate(at, false);
            if (!live() || (read & 1) || (read >> 56) != 0x44 ||
                (read & 0x000ffffffffff000ULL) != expected) return reject();
            const uint64_t access = translate(at, writing);
            if (!live() || access != read) return reject();
        }
        return live();
    }
};

#if defined(__APPLE__) && (defined(KERNEL) || defined(__KERNEL__))
struct AdspKernelTranslation {
    uint64_t operator()(uintptr_t va, bool writing) const {
#if defined(__aarch64__) || defined(__arm64__)
        // Same exception mask and context synchronization as the selected
        // XNU mmu_kvtop and mmu_kvtop_wpreflight. Retain the complete PAR.
        uint64_t daif, par, tcr;
        __asm__ volatile("mrs %0, tcr_el1" : "=r"(tcr));
        if (!(va >> 63) || ((tcr >> 30) & 3) != 2) return 1;
        if (writing) {
            __asm__ volatile("mrs %0, daif\nmsr daifset, #7\nat s1e1w, %2\n"
                             "isb sy\nmrs %1, par_el1\nmsr daif, %0"
                             : "=&r"(daif), "=&r"(par) : "r"(va) : "memory");
        } else {
            __asm__ volatile("mrs %0, daif\nmsr daifset, #7\nat s1e1r, %2\n"
                             "isb sy\nmrs %1, par_el1\nmsr daif, %0"
                             : "=&r"(daif), "=&r"(par) : "r"(va) : "memory");
        }
        return par;
#else
        (void)va; (void)writing;
        return 1;
#endif
    }
};
#endif
} // namespace nx769j_power
