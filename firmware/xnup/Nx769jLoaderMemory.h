// SPDX-License-Identifier: BSD-2-Clause-Patent
// Freestanding, naturally aligned DRAM operations for the resident loader.
#pragma once
#include <stddef.h>
#include <stdint.h>

typedef uint64_t nx_loader_word __attribute__((__may_alias__));

static inline void nx_loader_copy(void *destination, const void *source, size_t bytes) {
    volatile uint8_t *out = destination;
    const volatile uint8_t *in = source;
    // The loader runs with strict alignment and no SIMD. Volatile accesses
    // also keep the compiler from lowering these loops back to memcpy.
    if ((((uintptr_t)out | (uintptr_t)in) & 7) == 0) {
        volatile nx_loader_word *d = (volatile nx_loader_word *)out;
        const volatile nx_loader_word *s = (const volatile nx_loader_word *)in;
        while (bytes >= 32) {
            uint64_t a = s[0], b = s[1], c = s[2], e = s[3];
            d[0] = a; d[1] = b; d[2] = c; d[3] = e;
            s += 4; d += 4; bytes -= 32;
        }
        while (bytes >= 8) { *d++ = *s++; bytes -= 8; }
        out = (volatile uint8_t *)d;
        in = (const volatile uint8_t *)s;
    }
    while (bytes--) *out++ = *in++;
}

static inline void nx_loader_fill(void *destination, int value, size_t bytes) {
    volatile uint8_t *out = destination;
    while (bytes && ((uintptr_t)out & 7)) { *out++ = (uint8_t)value; --bytes; }
    if (bytes >= 8) {
        const uint64_t word = (uint64_t)(uint8_t)value * 0x0101010101010101ULL;
        volatile nx_loader_word *d = (volatile nx_loader_word *)out;
        while (bytes >= 32) {
            d[0] = word; d[1] = word; d[2] = word; d[3] = word;
            d += 4; bytes -= 32;
        }
        while (bytes >= 8) { *d++ = word; bytes -= 8; }
        out = (volatile uint8_t *)d;
    }
    while (bytes--) *out++ = (uint8_t)value;
}
