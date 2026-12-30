// SPDX-License-Identifier: BSD-2-Clause-Patent
// UEFI's reflected IEEE CRC-32. Keep the firmware service as the fallback.
#pragma once
#include <stdint.h>

#if defined(NX_LOADER_FAST_RESIDENT) && defined(__AARCH64EL__)
static inline int nx_loader_has_crc32(uint64_t isar0) {
    return ((isar0 >> 16) & 15u) == 1;
}

// Keep CRC instructions out of the baseline translation unit's other paths.
// CRC32X consumes a little-endian word. CRC32CX uses a different polynomial.
static __attribute__((noinline, target("+crc"))) UINT32
nx_loader_crc32_arm(const uint8_t *p, UINTN bytes) {
    uint32_t crc = ~0u;
    while (bytes && ((uintptr_t)p & 7u)) {
        __asm__("crc32b %w0, %w0, %w1" : "+r"(crc) : "r"(*p++));
        --bytes;
    }
    while (bytes >= 8) {
        uint64_t word;
        __builtin_memcpy(&word, __builtin_assume_aligned(p, 8), sizeof(word));
        __asm__("crc32x %w0, %w0, %1" : "+r"(crc) : "r"(word));
        p += 8;
        bytes -= 8;
    }
    while (bytes--) {
        __asm__("crc32b %w0, %w0, %w1" : "+r"(crc) : "r"(*p++));
    }
    return ~crc;
}
#endif

static inline EFI_STATUS nx_loader_crc32(EFI_BOOT_SERVICES *bs, const void *data,
                                          UINTN bytes, UINT32 *out) {
#if defined(NX_LOADER_FAST_RESIDENT) && defined(__AARCH64EL__)
    if (!data || !bytes || !out) return EFI_INVALID_PARAMETER;
    // The vendor image check runs before xnu_entry checks the exception level.
    uint64_t el, isar0;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
    if (el == 4) {
        __asm__ volatile("mrs %0, ID_AA64ISAR0_EL1" : "=r"(isar0));
        if (nx_loader_has_crc32(isar0)) {
            *out = nx_loader_crc32_arm(data, bytes);
            return EFI_SUCCESS;
        }
    }
#endif
    return bs->CalculateCrc32((VOID *)data, bytes, out);
}
