/* SPDX-License-Identifier: MIT */
/* The first page belongs to DarwinBoot. The next page is the PSCI entry. */
#define NX_DIAG_PAGES 48
#define NX_DIAG_HEADER 4096
#define NX_DIAG_COOKIE 0x3142444eU
struct nx_diag_handoff {
    unsigned long long mailbox;
    volatile unsigned int ready;
    volatile unsigned int stage;
    unsigned int kernel_watchdog;
    char log[3072];
};
