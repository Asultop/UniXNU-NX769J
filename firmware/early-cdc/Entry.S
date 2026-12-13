// SPDX-License-Identifier: MIT
// CPU1 enters with the MMU off. Do not borrow the firmware stack or vectors.
.section .text.entry,"ax"
.globl _start
_start:
    msr daifset, #15
    msr spsel, #1
    adr x1, stack_top
    mov sp, x1
    adr x1, vectors
    msr vbar_el1, x1
    isb
    adr x0, _start
    sub x0, x0, #4096
    bl observer
1:  wfe
    b 1b

.balign 2048
vectors:
.rept 16
    b fault
    .balign 128
.endr
fault:
    adr x0, _start
    sub x0, x0, #4096
    mov w1, #0xee0
    str w1, [x0, #12]
    dsb sy
    b 1b
