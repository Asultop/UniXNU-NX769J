/* SPDX-License-Identifier: MIT */
#ifndef NX769J_EARLY_CONSOLE_H
#define NX769J_EARLY_CONSOLE_H
#include <stdint.h>
#include <stddef.h>

/* 24A446, DEVELOPMENT only. DarwinBoot publishes owner once. CPU0 writes
 * everything else. The physical observer on CPU1 never modifies this page. */
#define NX_EARLY_MAGIC 0x31474f4c3732584eULL /* NX27LOG1 */
#define NX_EARLY_OWNER 0x3142444eU
#define NX_EARLY_BYTES 65536u
struct nx_early_console {
    uint64_t magic;
    uint32_t owner, head;
    uint64_t esr, elr, far;
    uint64_t lr, x0, x1;
    uint32_t reached[32];
    uint32_t heartbeat;
    int32_t peak_dC;
    uint32_t thermal_flags;
    uint8_t pad[52];
    uint8_t text[NX_EARLY_BYTES];
};
_Static_assert(offsetof(struct nx_early_console, reached) == 64, "start.s marks");
_Static_assert(offsetof(struct nx_early_console, esr) == 16, "start.s exception");
_Static_assert(offsetof(struct nx_early_console, lr) == 40, "start.s exception context");
_Static_assert(offsetof(struct nx_early_console, heartbeat) == 192, "XNU watchdog cache line");
_Static_assert(offsetof(struct nx_early_console, text) == 256, "DarwinBoot console");
_Static_assert(sizeof(struct nx_early_console) == 0x10100, "DarwinBoot extent");
#endif
