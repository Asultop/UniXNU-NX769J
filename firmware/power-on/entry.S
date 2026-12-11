/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "Nx769jBootLayout.h"
.section .text.entry,"ax"
.global _start
_start:
    // Incoming x0 is the live FDT. Keep it across stackless panel marks.
    mov x19, x0
    mov w0, #1
    bl nx_mark_stage
    adr x9, _start
    ldr x10, =(NX_BASE + NX_ENTRY)
    cmp x9, x10
    b.ne halt
    mov w0, #2
    bl nx_mark_stage
    mov x0, x19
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
    mov w0, #3
    bl nx_mark_stage
    mov x0, x19
    mrs x1, CurrentEL
    bl validate_abl
    cbz x0, halt
    ldr x9, =(NX_BASE + NX_SHIM)
    br x9
halt:
    wfe
    b halt

// One white tile per completed checkpoint. The board splash uses 1116 pixels
// per line at 32 bpp. Each tile is 80 x 32 with a 24-pixel gap.
// This runs under the ARM64 Linux physical entry contract, before SEC.
.global nx_mark_stage
.type nx_mark_stage, %function
nx_mark_stage:
    ldr x9, =(0xe3940000 + 900 * 4464 + 40 * 4)
    sub w10, w0, #1
    mov w11, #(104 * 4)
    umaddl x9, w10, w11, x9
    mov w10, #32
    mov w11, #-1
    mov x14, #4464
1:  mov x12, x9
    mov w13, #80
2:  str w11, [x12], #4
    subs w13, w13, #1
    b.ne 2b
    add x9, x9, x14
    subs w10, w10, #1
    b.ne 1b
    dsb sy
    ret
