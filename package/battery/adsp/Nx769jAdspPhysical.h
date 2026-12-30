// SPDX-License-Identifier: BSD-2-Clause-Patent
// XNU physical sink for the two board ADSP carveouts. The caller retains
// exclusive ownership and the authenticated image throughout each mapping.
#pragma once
#include "Nx769jAdspTail.h"
#if defined(__APPLE__) && (defined(KERNEL) || defined(__KERNEL__))
#include <IOKit/IOLib.h>
#include <IOKit/IODeviceMemory.h>
#endif

namespace nx769j_power {
// A mapping request alone cannot prove the resulting ARM memory type.
// The owner must attest the actual Normal noncached RAM mapping, including
// its physical extent, before a transfer with a partial final word.
struct AdspPhysicalMapper {
    // A legacy map policy remains an additional veto. It cannot substitute
    // for the caller's grant or for the actual translation of this mapping.
    void *context = nullptr;
    bool (*normalRam)(void *, uint32_t, uintptr_t, uint32_t) = nullptr;
    AdspTailMapping *tails = nullptr;

    template<class Live>
    bool bound(Live &call) const {
        auto *guard = tails;
        return guard && call() && guard == tails && guard->matches(call.owner, call.generation) &&
               call() && guard == tails;
    }

    template<class Live, class Translate>
    bool verifyTail(uint32_t pa, uintptr_t va, uint32_t count, bool writing,
                    Live &call, Translate &&translate) const {
        auto *guard = tails;
        if (!bound(call) || (normalRam && !normalRam(context, pa, va, count)) ||
            guard != tails || !bound(call)) return false;
        return guard->check(pa, va, count, writing, [&](uintptr_t at, bool write) {
            return bound(call) && guard == tails ? translate(at, write) : uint64_t(1);
        }) && guard == tails && bound(call);
    }

    template<class Live, class Visit>
    bool map(uint32_t address, uint32_t count, bool writing, Live &call, Visit visit) const {
#if defined(__APPLE__) && (defined(KERNEL) || defined(__KERNEL__))
        const bool tail = (count & 3) != 0;
        if (!bound(call)) return false;
        IOOptionBits options = kIOMapAnywhere | (tail ? kIOMapWriteCombineCache : kIOMapInhibitCache);
        if (tail) options |= kIOMapUnique;
        if (!writing) options |= kIOMapReadOnly;
        auto *mem = IODeviceMemory::withRange(address, count);
        auto *mapping = mem ? mem->map(options) : nullptr;
        const uintptr_t va = mapping ? mapping->getVirtualAddress() : 0;
        bool ok = va && !(va & 3) && mapping->getPhysicalAddress() == address &&
                  mapping->getLength() >= count && va <= UINTPTR_MAX - (count - 1);
        if (ok) {
            if (tail) {
                constexpr IOOptionBits flags = kIOMapReadOnly | kIOMapCacheMask;
                ok = (mapping->getMapOptions() & flags) == (options & flags) &&
                     verifyTail(address, va, count, writing, call, AdspKernelTranslation{});
            }
            if (ok) ok = bound(call) && visit(reinterpret_cast<volatile uint32_t *>(va), tail);
            // Order even a prefix written before a revocation.
            __asm__ volatile("dsb sy" ::: "memory");
        }
        if (mapping) mapping->release();
        if (mem) mem->release();
        return ok && bound(call);
#else
        (void)address; (void)count; (void)writing; (void)call; (void)visit;
        return false;
#endif
    }
};

template<class Mapper>
struct AdspMappedSink {
    Mapper mapper{};

    template<class Live>
    bool write(uint32_t address, const uint8_t *source, uint32_t count, Live &live) {
        return transfer<true>(address, source, count, live);
    }
    template<class Live>
    bool verify(uint32_t address, const uint8_t *source, uint32_t count, Live &live) {
        return transfer<false>(address, source, count, live);
    }

private:
    template<bool Writing, class Live>
    bool transfer(uint32_t address, const uint8_t *source, uint32_t count, Live &live) {
        if (!source || (!adspExtent(AdspBoot::Dtb, address, count) &&
                        !adspExtent(AdspBoot::Dsp, address, count)) || !live()) return false;
        return mapper.map(address, count, Writing, live, [&](volatile uint32_t *words, bool normal) {
            if (!words || (reinterpret_cast<uintptr_t>(words) & 3) || ((count & 3) && !normal))
                return false;
            const uint32_t whole = count & ~3u;
            for (uint32_t offset = 0; offset < whole; offset += 4) {
                uint32_t word;
                __builtin_memcpy(&word, source + offset, sizeof(word));
                if (!live()) return false;
                if constexpr (Writing) words[offset / 4] = word;
                else if (words[offset / 4] != word) return false;
            }
            auto *bytes = reinterpret_cast<volatile uint8_t *>(words);
            for (uint32_t offset = whole; offset < count; ++offset) {
                if (!live()) return false;
                if constexpr (Writing) bytes[offset] = source[offset];
                else if (bytes[offset] != source[offset]) return false;
            }
            return true;
        });
    }
};
using AdspPhysicalSink = AdspMappedSink<AdspPhysicalMapper>;
} // namespace nx769j_power
