// SPDX-License-Identifier: BSD-2-Clause-Patent
// QEMU virt fixture for XNUP -> Mach-O staging -> boot_args -> diagnostic entry.
#include "Nx769jMachO.h"
#include "Nx769jBootArgs.h"
static void print(const char *s) {
    volatile uint32_t *uart = (volatile uint32_t *)0x09000000;
    while (*s) *uart = (uint8_t)*s++;
}
void probe(void) {
    struct nx_xnup_directory directory;
    struct nx_macho_image image;
    struct nx_boot_args *args = (struct nx_boot_args *)0x46005000;
    struct nx_boot_span available = {0x46000000, 0x100000};
    struct nx_boot_input input = {0};
    const struct nx_xnup_entry *kernel = 0, *command = 0;
    unsigned i, intact = 1;
    for (i = 0; i < sizeof(*args); ++i) ((uint8_t *)args)[i] = 0xa5;
    if (nx_xnup_parse((const uint8_t *)0x48000000, NX_TEST_PAYLOAD_BYTES, 1048576, &directory)) {
        kernel = nx_xnup_find(&directory, "kernel"); command = nx_xnup_find(&directory, "cmdline");
    }
    if (kernel && command && nx_macho_stage(kernel->data, kernel->size,
        (uint8_t *)0x46000000, 8192, &image) == NX_MACHO_OK && !image.fixups_bytes) {
        input.virtual_base = image.low; input.physical_base = available.base;
        input.memory_size = input.memory_size_actual = available.bytes;
        input.kernel = (struct nx_boot_span){available.base, image.high - image.low};
        input.tree = (struct nx_boot_span){0x46004000, 4096};
        input.arguments = (struct nx_boot_span){0x46005000, 4096};
        input.command_line = command->data; input.command_bytes = command->size;
        input.available = &available; input.available_count = 1;
#ifdef NX_TEST_BAD_LAYOUT
        input.tree.base = input.kernel.base;
#endif
        if (nx_boot_args_build(&input, args) == NX_BOOT_OK) {
            __asm__ volatile("dsb sy\nic iallu\ndsb sy\nisb" ::: "memory");
            uint64_t (*entry)(const struct nx_boot_args *) =
                (uint64_t (*)(const struct nx_boot_args *))(uintptr_t)(0x46000000 + image.entry - image.low);
            if (entry(args) == available.bytes && args->device_tree == image.low + 0x4000)
                print("NX769J boot_args probe ARGS_ENTRY_RETURNED\n");
            else print("NX769J boot_args probe BAD_RESULT\n");
        } else {
            for (i = 0; i < sizeof(*args); ++i) if (((uint8_t *)args)[i] != 0xa5) intact = 0;
            print(intact ? "NX769J boot_args probe REJECT_UNCHANGED\n" : "NX769J boot_args probe PARTIAL_WRITE\n");
        }
    } else print("NX769J boot_args probe INVALID_FIXTURE\n");
    const uint64_t exit_args[2] = {0x20026, 0};
    register uint64_t operation __asm__("x0") = 0x20;
    register const uint64_t *argument __asm__("x1") = exit_args;
    __asm__ volatile("hlt #0xf000" : "+r"(operation) : "r"(argument) : "memory");
    for (;;) __asm__ volatile("wfe");
}
__asm__(".text\n.global _start\n_start:\nldr x0, =0x47000000\nmov sp, x0\nbl probe\n1: wfe\nb 1b\n");
