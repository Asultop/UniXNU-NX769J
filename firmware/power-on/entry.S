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
    sub x20, x9, x10
    cbz x20, placement_ok
    cmp x20, #NX_ABL_GZIP_OFFSET
    b.ne halt
placement_ok:
    mov w0, #2
    bl nx_mark_stage
    mov x0, x19
    // Never use an unchecked Image length as a relocation bound. Keep it
    // in a callee-saved register across validation of the FDT and FAT.
    ldr x10, =NX_BASE
    add x10, x10, x20
    ldr x21, [x10, #16]
    ldr x11, =(NX_FAT + NX_FAT_LEGACY)
    cmp x21, x11
    b.eq size_ok
    ldr x11, =(NX_FAT + NX_FAT_LARGE)
    cmp x21, x11
    b.ne halt
size_ok:
    add x10, x10, x21
    cmp x0, x10
    b.lo halt
    ldr x10, =(NX_LIMIT - 40)
    cmp x0, x10
    b.hi halt
    tst x0, #7
    b.ne halt
    // The stack is in bundle padding, above the entry and below the stock shim.
    ldr x10, =(NX_BASE + NX_SHIM)
    add x10, x10, x20
    mov sp, x10
    mov w0, #3
    bl nx_mark_stage
    mov x0, x19
    mrs x1, CurrentEL
    ldr x2, =NX_BASE
    add x2, x2, x20
    bl validate_abl
    cbz x0, halt
    ldr x4, =(NX_BASE + NX_SHIM)
    cbz x20, enter_bootshim
    // The stock gzip loader adds 512 KiB. Run the downward copy from the
    // validated FD destination so it cannot overwrite its own instructions.
    // BootShim replaces this scratch code with the real FD immediately after.
    ldr x2, =NX_BASE
    add x1, x2, x20
    add x3, x2, x21
    adr x9, copy_bundle
    adr x10, copy_bundle_end
    ldr x11, =NX_FD_ADDRESS
    mov x12, x11
1:  ldr x13, [x9], #8
    str x13, [x12], #8
    cmp x9, x10
    b.lo 1b
    dsb sy
    ic iallu
    dsb sy
    isb
    br x11
enter_bootshim:
    br x4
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

// x0 stays the validated FDT. The ARM64 Linux entry contract requires M=C=0.
// This detached code has no stack, literal pool, or external PC-relative branch.
.p2align 3
copy_bundle:
1:  ldp x5, x6, [x1], #16
    stp x5, x6, [x2], #16
    cmp x2, x3
    b.lo 1b
    dsb sy
    ic iallu
    dsb sy
    isb
    br x4
.p2align 3
copy_bundle_end:
