// SPDX-License-Identifier: BSD-2-Clause-Patent
// QEMU virt fixture. Addresses here belong solely to the test machine.
#include "Nx769jXnup.h"

static void print(const char *text) {
    volatile uint32_t *uart = (volatile uint32_t *)0x09000000;
    while (*text) *uart = (uint32_t)(uint8_t)*text++;
}

void probe(void) {
    struct nx_xnup_directory directory;
    const int accepted = nx_xnup_parse((const uint8_t *)0x48000000,
                                     NX_TEST_PAYLOAD_BYTES, 1048576, &directory);
    print(accepted ? "NX769J XNUP parser ACCEPT\n" : "NX769J XNUP parser REJECT\n");
    const uint64_t exit_args[2] = {0x20026, 0};
    register uint64_t operation __asm__("x0") = 0x20;
    register const uint64_t *argument __asm__("x1") = exit_args;
    __asm__ volatile("hlt #0xf000" : "+r"(operation) : "r"(argument) : "memory");
    for (;;) __asm__ volatile("wfe");
}

__asm__(".text\n.global _start\n_start:\n"
        "ldr x0, =0x47000000\nmov sp, x0\nbl probe\n1: wfe\nb 1b\n");
