// SPDX-License-Identifier: BSD-2-Clause-Patent
// Windows AArch64 stack-probe ABI. x15 holds the allocation in 16-byte units.
// Probe downward without changing SP or x15. x16/x17 are ABI scratch registers.
.text
.p2align 2
.globl __chkstk
__chkstk:
    mov x16, sp
    lsl x17, x15, #4
1:
    cmp x17, #4096
    b.lo 2f
    sub x16, x16, #4096
    ldr xzr, [x16]
    sub x17, x17, #4096
    b 1b
2:
    sub x16, x16, x17
    ldr xzr, [x16]
    ret
