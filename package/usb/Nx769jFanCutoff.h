// SPDX-License-Identifier: MIT
// Opt-in marker in reserved mailbox bytes. No address comes from the kernel.
#pragma once
#include <stdint.h>
#define NX_FAN_ARMED 0x314e4146u
static inline int nx_fan_armed(const volatile uint8_t *pad)
{
    if (!pad) return 0;
    uint32_t tag = 0;
    for (unsigned i=0;i<4;++i) tag |= ((uint32_t)pad[4+i]) << (8*i);
    return tag == NX_FAN_ARMED;
}
static inline int nx_fan_cutoff(volatile uint32_t *pins)
{
    if (!pins || pins[0] != 0x1ac0 || !(pins[1] & 2u)) return 0;
    pins[1] = 0;
#if defined(__aarch64__) || defined(__arm64__)
    __asm__ volatile("dsb sy" ::: "memory");
#endif
    return (pins[1] & 2u) ? -1 : 1;
}
