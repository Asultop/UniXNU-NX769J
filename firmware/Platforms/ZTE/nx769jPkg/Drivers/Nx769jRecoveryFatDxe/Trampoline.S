// SPDX-License-Identifier: BSD-2-Clause-Patent
// x0 = original FDT, x1 = Image base, x2 = original 64-byte header.
// Linked into the board DXE and copied into identity-mapped EfiLoaderCode.
.text
.p2align 6
.globl NxTrampoline
.globl NxTrampolineEnd
NxTrampoline:
    msr daifset, #0xf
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
    mrs x4, CurrentEL
    cmp x4, #8
    b.eq 2f
    mrs x4, sctlr_el1
    bic x4, x4, #1
    bic x4, x4, #4
    bic x4, x4, #4096
    msr sctlr_el1, x4
    b 3f
2:  mrs x4, sctlr_el2
    bic x4, x4, #1
    bic x4, x4, #4
    bic x4, x4, #4096
    msr sctlr_el2, x4
3:  isb
    mov x16, x1
    mov x1, xzr
    mov x2, xzr
    mov x3, xzr
    br x16
NxTrampolineEnd:
