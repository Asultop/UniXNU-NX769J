// Board handoff fixture for QEMU virt. The physical handset FD is replaced
// with this diagnostic in the emulator only. No disk device is attached.
#include "Nx769jBootLayout.h"
.text
.global _start
_start:
#ifdef START_ABL
    // Exercise early physical accesses with strict alignment checks.
    mrs x5, CurrentEL
    cmp x5, #8
    b.ne 1f
    mrs x5, sctlr_el2
    orr x5, x5, #2
    msr sctlr_el2, x5
    b 2f
1:  mrs x5, sctlr_el1
    orr x5, x5, #2
    msr sctlr_el1, x5
2:  isb
#ifndef TEST_FDT
#define TEST_FDT 0xb7390000
#endif
#ifndef TEST_BASE
#define TEST_BASE NX_BASE
#endif
    ldr x0, =TEST_FDT
    ldr x4, =TEST_BASE
    br x4
#elif defined(CHECK_ANDROID)
    cbnz x1, fail
    cbnz x2, fail
    cbnz x3, fail
    ldr x4, =(0xe3940000 + 900 * 4464 + 40 * 4)
    mov w6, #8
4:  ldr w5, [x4]
    cmn w5, #1
    b.ne fail
    add x4, x4, #(104 * 4)
    subs w6, w6, #1
    b.ne 4b
    ldr x4, =(NX_BASE + TEST_IMAGE_SIZE - 4)
    ldr w5, [x4]
    ldr w6, =0x6e785546
    cmp w5, w6
    b.ne fail
    ldr x4, =0xb7390000
    cmp x0, x4
    b.ne fail
    ldr w5, [x0]
    ldr w6, =0xedfe0dd0
    cmp w5, w6
    b.ne fail
    ldr x4, =0xb7591000
    ldr w5, [x4]
    ldr w6, =0x12345678
    cmp w5, w6
    b.ne fail
    mrs x4, CurrentEL
    cmp x4, #8
    b.eq 1f
    mrs x4, sctlr_el1
    b 2f
1:  mrs x4, sctlr_el2
2:  ldr x5, =(NX_BASE + NX_INFO + NX_ENTRY_SCTLR_OFFSET)
    ldr x5, [x5]
    cmp x4, x5
    b.ne fail
    ldr x5, =NX_ANDROID_MARKS
    mov x7, #4
5:  ldr w6, [x5]
    cmn w6, #1
    b.ne fail
    add x5, x5, #(104 * 4)
    subs x7, x7, #1
    b.ne 5b
    tst x4, #1
    b.ne fail
    mrs x4, daif
    and x4, x4, #0x3c0
    cmp x4, #0x3c0
    b.ne fail
    ldr x4, =NX_BASE
    ldr x5, =(NX_BASE + NX_INFO + 16)
    mov x6, #8
3:  ldr x7, [x4], #8
    ldr x8, [x5], #8
    cmp x7, x8
    b.ne fail
    subs x6, x6, #1
    b.ne 3b
    adr x1, pass
    b report
fail:
    adr x1, bad
report:
    mov x0, #4
    hlt #0xf000
    mov x0, #0x20
    adr x1, reason
    hlt #0xf000
    b .
pass: .asciz "PASS restored header, FDT, initrd, DAIF, MMU and x0-x3\n"
bad: .asciz "FAIL Android handoff contract\n"
.p2align 3
reason: .quad 0x20026, 0
#else
    // Simulate returning from ExitBootServices into the detached trampoline.
    ldr x1, =NX_BASE
    ldr x2, =(NX_BASE + NX_INFO + 16)
    ldr x3, =(NX_BASE + NX_INFO + NX_ENTRY_SCTLR_OFFSET)
    ldr x3, [x3]
    // Model a secondary firmware changing alignment policy before exit.
    bic x4, x3, #2
    mrs x5, CurrentEL
    cmp x5, #8
    b.eq 1f
    msr sctlr_el1, x4
    b 2f
1:  msr sctlr_el2, x4
2:  isb
    bl NxAndroidExitMark
    b NxTrampoline
#endif
