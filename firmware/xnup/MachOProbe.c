// SPDX-License-Identifier: BSD-2-Clause-Patent
// QEMU virt only. Execute a relocation-free diagnostic Mach-O from XNUP.
#include "Nx769jMachO.h"
static void print(const char *s) {
    volatile uint32_t *uart = (volatile uint32_t *)0x09000000;
    while (*s) *uart = (uint8_t)*s++;
}
void probe(void) {
    struct nx_xnup_directory directory;
    struct nx_macho_image image;
    uint8_t *target = (uint8_t *)0x46000000;
    const struct nx_xnup_entry *kernel = 0;
    unsigned i, intact = 1;
    for (i = 0; i < 8192; ++i) target[i] = 0xa5;
    if (nx_xnup_parse((const uint8_t *)0x48000000, NX_TEST_PAYLOAD_BYTES,
                      1048576, &directory)) kernel = nx_xnup_find(&directory, "kernel");
    if (kernel && nx_macho_stage(kernel->data, kernel->size, target, 8192, &image) == NX_MACHO_OK) {
        // The synthetic fixture has no chained fixups. A production XNU image
        // requires the resident loader's separate relocation and PAC path.
        if (image.fixups_bytes) print("NX769J MachO probe FIXUPS_PENDING\n");
        else if (image.threaded_bytes) print("NX769J MachO probe SELF_RELOCATION_PENDING\n");
        else {
            for (i = 4100; i < 4224; ++i) if (target[i]) intact = 0;
            if (target[4096] != 1 || target[4099] != 4 || target[4224] != 0xa5) intact = 0;
            __asm__ volatile("dsb sy\nic iallu\ndsb sy\nisb" ::: "memory");
            uint64_t (*entry)(void) = (uint64_t (*)(void))(target + (image.entry - image.low));
            if (intact && entry() == 0x769) print("NX769J MachO probe STAGED_ENTRY_RETURNED\n");
            else print("NX769J MachO probe BAD_RESULT\n");
        }
    } else {
        for (i = 0; i < 8192; ++i) if (target[i] != 0xa5) intact = 0;
        print(intact ? "NX769J MachO probe REJECT_UNCHANGED\n" : "NX769J MachO probe PARTIAL_WRITE\n");
    }
    const uint64_t args[2] = {0x20026, 0};
    register uint64_t operation __asm__("x0") = 0x20;
    register const uint64_t *argument __asm__("x1") = args;
    __asm__ volatile("hlt #0xf000" : "+r"(operation) : "r"(argument) : "memory");
    for (;;) __asm__ volatile("wfe");
}
__asm__(".text\n.global _start\n_start:\nldr x0, =0x47000000\nmov sp, x0\nbl probe\n1: wfe\nb 1b\n");
