// SPDX-License-Identifier: BSD-2-Clause-Patent
// x0 = ABL FDT, x1 = Image base, x2 = saved header, x3 = incoming SCTLR.
#include "../../Include/Nx769jBootLayout.h"
// Linked into the board DXE and copied into identity-mapped EfiLoaderCode.
.text
.p2align 6
.globl NxTrampoline
.globl NxTrampolineEnd
NxTrampoline:
    msr daifset, #0xf
    mov x15, #1
    bl android_mark
    ldp x4, x5, [x2]
    ldp x6, x7, [x2, #16]
    ldp x8, x9, [x2, #32]
    ldp x10, x11, [x2, #48]
    stp x4, x5, [x1]
    stp x6, x7, [x1, #16]
    stp x8, x9, [x1, #32]
    stp x10, x11, [x1, #48]
    mrs x4, ctr_el0
    ubfx x4, x4, #16, #4
    mov x5, #4
    lsl x5, x5, x4
    mov x4, x1
    add x6, x1, #64
1:  dc cvac, x4
    add x4, x4, x5
    cmp x4, x6
    b.lo 1b
    dsb sy
    ic iallu
    dsb sy
    isb
    // Resume the control state supplied by ABL, including alignment policy.
    // The shim has already verified that its saved M and C bits are clear.
    mov x15, #2
    bl android_mark
    mrs x4, CurrentEL
    cmp x4, #8
    b.eq 2f
    msr sctlr_el1, x3
    b 3f
2:  msr sctlr_el2, x3
3:  isb
    mov x15, #3
    bl android_mark
    mov x16, x1
    mov x1, xzr
    mov x2, xzr
    mov x3, xzr
    br x16
// Stackless. Each white tile is 80 x 32 pixels on the separate Android row.
// Flush each row while this code still uses the firmware translation tables.
android_mark:
    ldr x9, =NX_ANDROID_MARKS
    mov w10, #(104 * 4)
    madd x9, x15, x10, x9
    mov w10, #32
    mov w11, #-1
1:  mov x12, x9
    mov w13, #80
2:  str w11, [x12]
    cmp x15, #3
    b.eq 3f
    dc cvac, x12
3:  add x12, x12, #4
    subs w13, w13, #1
    b.ne 2b
    mov x14, #4464
    add x9, x9, x14
    subs w10, w10, #1
    b.ne 1b
    dsb sy
    ret
    .ltorg
NxTrampolineEnd:

// Called directly from DXE after a successful ExitBootServices return.
.globl NxAndroidExitMark
NxAndroidExitMark:
    mov x15, #0
    b android_mark
