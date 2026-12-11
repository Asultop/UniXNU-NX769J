/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "Nx769jBootLayout.h"
.section .text.entry,"ax"
.global _start
_start:
    adr x9, _start
    ldr x10, =(NX_BASE + NX_ENTRY)
    cmp x9, x10
    b.ne halt
    // The stack is in bundle padding, above the entry and below the stock shim.
    ldr x10, =(NX_BASE + NX_END)
    cmp x0, x10
    b.lo halt
    ldr x10, =(NX_LIMIT - 40)
    cmp x0, x10
    b.hi halt
    tst x0, #7
    b.ne halt
    ldr x10, =(NX_BASE + NX_SHIM)
    mov sp, x10
    mrs x1, CurrentEL
    bl validate_abl
    cbz x0, halt
    ldr x9, =(NX_BASE + NX_SHIM)
    br x9
halt:
    wfe
    b halt
