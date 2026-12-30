/* SPDX-License-Identifier: MIT */
#ifndef NX769J_EARLY_CONSOLE_H
#define NX769J_EARLY_CONSOLE_H
#include <stdint.h>
#include <stddef.h>
#include "Nx769jObserverUsb.h"

/* 24A446, DEVELOPMENT only. DarwinBoot publishes owner once. The observer
 * never writes the original 0x10100-byte console or watchdog fields. */
#define NX_EARLY_MAGIC 0x31474f4c3732584eULL /* NX27LOG1 */
#define NX_EARLY_OWNER 0x3142444eU
#define NX_SWIPE_MAGIC 0x31505753u
#define NX_HOT_MAGIC 0x31544f48u
#define NX_STOP_MAGIC 0x3154534eu /* NST1, requires the live gesture worker */
#define NX_STOP_INDEPENDENT 0x3254534eu /* NST2, extended mailbox owned by CDC */
#define NX_STOP_QUIESCED 0x10000u
#define NX_STOP_BUSY_BUFFERS 0x20000u
#define NX_STOP_FAILED 0x40000u
#define NX_STOP_GPU_PARKED 0x80000u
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
    union {
        uint8_t pad[32];
        struct {
            uint8_t usb_fan[8];
            uint32_t stop_ready, stop_status;
            uint64_t stop_ack, stop_reserved;
        };
    };
    uint8_t text[NX_EARLY_BYTES];
    /* CPU1 writes this line only after the matching kernel opts in. */
    uint64_t swipe_command;
    uint64_t hot_command;
    uint64_t stop_command;
    uint8_t swipe_pad[40];
#ifdef NX769J_OBSERVER_USB_STATUS
    struct nx_observer_usb_status usb;
#endif
};
_Static_assert(offsetof(struct nx_early_console, reached) == 64, "start.s marks");
_Static_assert(offsetof(struct nx_early_console, esr) == 16, "start.s exception");
_Static_assert(offsetof(struct nx_early_console, lr) == 40, "start.s exception context");
_Static_assert(offsetof(struct nx_early_console, heartbeat) == 192, "XNU watchdog cache line");
_Static_assert(offsetof(struct nx_early_console, text) == 256, "DarwinBoot console");
_Static_assert(offsetof(struct nx_early_console, swipe_command) == 0x10100, "DarwinBoot extent");
_Static_assert(offsetof(struct nx_early_console, hot_command) == 0x10108, "CPU1 single writer");
_Static_assert(offsetof(struct nx_early_console, stop_ready) == 232, "XNU capability");
_Static_assert(offsetof(struct nx_early_console, stop_ack) == 240, "XNU stop acknowledgement");
_Static_assert(offsetof(struct nx_early_console, stop_command) == 0x10110, "CPU1 shutdown request");
#ifdef NX769J_OBSERVER_USB_STATUS
_Static_assert(offsetof(struct nx_early_console, usb) == 0x10140, "observer-only status line");
_Static_assert(sizeof(struct nx_early_console) == 0x10180, "observer USB status extent");
#else
_Static_assert(sizeof(struct nx_early_console) == 0x10140, "isolated observer line");
#endif
#endif
