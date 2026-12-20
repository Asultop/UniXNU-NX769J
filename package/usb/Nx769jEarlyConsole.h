/* SPDX-License-Identifier: MIT */
#ifndef NX769J_EARLY_CONSOLE_H
#define NX769J_EARLY_CONSOLE_H
#include <stdint.h>
#include <stddef.h>

/* 24A446, DEVELOPMENT only. DarwinBoot publishes owner once. The observer
 * never writes the original 0x10100-byte console or watchdog fields. */
#define NX_EARLY_MAGIC 0x31474f4c3732584eULL /* NX27LOG1 */
#define NX_EARLY_OWNER 0x3142444eU
#define NX_SWIPE_MAGIC 0x31505753u
#define NX_HOT_MAGIC 0x31544f48u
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
    uint32_t swipe_ready;
    uint32_t hot_version, hot_reserved;
    uint64_t hot_ack;
    uint8_t pad[32];
    uint8_t text[NX_EARLY_BYTES];
    /* CPU1 writes this line only after the matching kernel opts in. */
    uint64_t swipe_command;
    uint64_t hot_command;
    uint8_t swipe_pad[48];
};
_Static_assert(offsetof(struct nx_early_console, reached) == 64, "start.s marks");
_Static_assert(offsetof(struct nx_early_console, esr) == 16, "start.s exception");
_Static_assert(offsetof(struct nx_early_console, lr) == 40, "start.s exception context");
_Static_assert(offsetof(struct nx_early_console, heartbeat) == 192, "XNU watchdog cache line");
_Static_assert(offsetof(struct nx_early_console, text) == 256, "DarwinBoot console");
_Static_assert(offsetof(struct nx_early_console, swipe_command) == 0x10100, "DarwinBoot extent");
_Static_assert(offsetof(struct nx_early_console, hot_command) == 0x10108, "CPU1 single writer");
_Static_assert(sizeof(struct nx_early_console) == 0x10140, "isolated observer line");
#endif
