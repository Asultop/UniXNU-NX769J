// SPDX-License-Identifier: BSD-2-Clause-Patent
// DarwinBoot EL1 entry contract: x0=boot_args PA, x1=entry PA,
// x2=owned identity-mapped allocation, x3=allocation size.
// XNU initializes its own PAC keys and rebases/signs threaded starts.
// EFI allocations outside the donation remain reserved. This entry is one-way.
.text
.balign 4096
.global nx769j_entry_start
.global nx769j_enter
nx769j_entry_start:
nx769j_enter:
    msr daifset, #15
    add x5, x2, x3
    mrs x6, ctr_el0
    ubfx x6, x6, #16, #4
    mov x7, #4
    lsl x6, x7, x6
    sub x7, x6, #1
    bic x4, x2, x7
    dsb sy
1:
    dc civac, x4
    add x4, x4, x6
    cmp x4, x5
    b.lo 1b
    dsb sy
    ic iallu
    dsb sy
    isb
    mrs x4, sctlr_el1
    bic x4, x4, #1
    bic x4, x4, #4
    bic x4, x4, #0x1000
    msr sctlr_el1, x4
    isb
    tlbi vmalle1
    dsb sy
    isb
    // Do not return through the EFI stack with translation disabled.
    mov x30, xzr
    br x1
// PSCI CPU_ON places the context (boot_args PA) in x0. Only the secondary
// uses this vector. It starts MMU-off and does not inherit an EFI stack.
.balign 64
.global nx769j_secondary
nx769j_secondary:
    msr daifset, #15
    msr spsel, #1
    mrs x2, CurrentEL
    cmp x2, #4
    b.ne 3f
    ldr x1, [x0, #1152]
    mov x30, xzr
    isb
    br x1
3:  wfe
    b 3b
.global nx769j_entry_end
nx769j_entry_end:
