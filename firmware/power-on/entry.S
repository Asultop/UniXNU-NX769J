/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "Nx769jBootLayout.h"
.section .text.entry,"ax"
.global _start
_start:
    // Incoming x0 is the live FDT. Keep it across stackless panel marks.
    mov x19, x0
    isb
    mrs x22, cntvct_el0
    b .Lentry_body
.Lentry_time_tag:
    .if (.Lentry_time_tag - _start) != NX_ENTRY_TIME_TAG_OFFSET
    .error "entry timing tag offset"
    .endif
    .quad NX_ENTRY_TIME_TAG
.Lentry_body:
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
    mov x2, x0                  // first byte after the CRC and copy pass
    mov x0, x19                 // original live FDT for both placements
    isb
    mrs x23, cntvct_el0
    ldr x24, =(NX_BASE + NX_INFO + NX_ENTRY_TIME_OFFSET)
    ldr x25, .Lentry_time_tag
    // The canonical address may still contain shifted kernel bytes.
    // Invalidate at the source and publish only after the entire copy.
    str xzr, [x24, x20]
    ldr x4, =(NX_BASE + NX_SHIM)
    cbz x20, publish_entry_time
    // The stock gzip loader adds 512 KiB. Run the downward copy from the
    // validated FD destination so it cannot overwrite its own instructions.
    // BootShim replaces this scratch code with the real FD immediately after.
    add x1, x2, x20
    ldr x3, =NX_BASE
    add x3, x3, x21             // absolute bundle end, independent of x2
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
#if ((NX_FAT + NX_FAT_LEGACY) & 63) || ((NX_FAT + NX_FAT_LARGE) & 63) || (NX_ABL_GZIP_OFFSET < 64)
#error "the two checked bundle lengths and shift must permit a 64-byte forward copy"
#endif
    // Both accepted sizes are multiples of 64. The checked destination
    // trails the source by 512 KiB, so every group is read before its stores.
1:  ldp x5, x6, [x1], #16
    ldp x7, x8, [x1], #16
    ldp x9, x10, [x1], #16
    ldp x11, x12, [x1], #16
    stp x5, x6, [x2], #16
    stp x7, x8, [x2], #16
    stp x9, x10, [x2], #16
    stp x11, x12, [x2], #16
    cmp x2, x3
    b.lo 1b
    dsb sy
    ic iallu
    dsb sy
    isb
publish_entry_time:
    // The fixed-placement branch and the detached copy both arrive here.
    // A torn record is ignored. It never authorizes entry or relocation.
    mrs x5, cntvct_el0
    mrs x6, cntfrq_el0
    stp x22, x23, [x24, #16]
    stp x5, x6, [x24, #32]
    stp x20, x21, [x24, #48]
    eor x7, x22, x23
    eor x7, x7, x5
    eor x7, x7, x6
    eor x7, x7, x20
    eor x7, x7, x21
    eor x7, x7, x25
    str x7, [x24, #8]
    dsb sy
    str x25, [x24]
    dsb sy
    br x4
.p2align 3
copy_bundle_end:

// The shifted path calls this only after validation, on complete 64-byte
// kernel blocks. The destination trails the source by 512 KiB. Load every
// word once, then feed the same values to the IEEE CRC and the stores.
// The detached copy below the kernel still synchronizes the whole bundle.
.global nx_move_crc_blocks
.type nx_move_crc_blocks, %function
nx_move_crc_blocks:
    mov w3, #-1
1:  ldp x4, x5, [x0]
    ldp x6, x7, [x0, #16]
    ldp x8, x9, [x0, #32]
    ldp x10, x11, [x0, #48]
    add x0, x0, #64
    crc32x w3, w3, x4
    stp x4, x5, [x1]
    crc32x w3, w3, x5
    crc32x w3, w3, x6
    stp x6, x7, [x1, #16]
    crc32x w3, w3, x7
    crc32x w3, w3, x8
    stp x8, x9, [x1, #32]
    crc32x w3, w3, x9
    crc32x w3, w3, x10
    stp x10, x11, [x1, #48]
    crc32x w3, w3, x11
    add x1, x1, #64
    subs x2, x2, #64
    b.ne 1b
    mvn w0, w3
    ret
.size nx_move_crc_blocks, . - nx_move_crc_blocks
