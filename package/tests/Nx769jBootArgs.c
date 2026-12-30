// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jBootArgs.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static struct nx_boot_input fixture(void) {
    static const struct nx_boot_span available[] = {{0x880000000ULL, 0x02f700000ULL},
        {0x8b0000000ULL, 0x008f00000ULL}, {0x8c0000000ULL, 0x140000000ULL},
        {0xa00000000ULL, 0x200000000ULL}};
    static const struct nx_boot_span reserved[] = {{0x884000000ULL, 0x1000}};
    struct nx_boot_input input = {0};
    input.virtual_base = 0xfffffff007004000ULL;
    input.physical_base = 0x880000000ULL;
    input.memory_size = 0x380000000ULL;
    input.memory_size_actual = 0x378000000ULL;
    input.kernel = (struct nx_boot_span){0x880004000ULL, 0x2000000};
    input.ramdisk = (struct nx_boot_span){0x882004000ULL, 0x400000};
    input.tree = (struct nx_boot_span){0x882404000ULL, 4096};
    input.arguments = (struct nx_boot_span){0x882405000ULL, 4096};
    input.command_line = (const uint8_t *)"-v serial=3 nx769j-bringup=power";
    input.command_bytes = strlen((const char *)input.command_line) + 1;
    input.available = available; input.available_count = 4;
    input.reserved = reserved; input.reserved_count = 1;
    return input;
}
static unsigned refusals;
static void rejects(struct nx_boot_input input, enum nx_boot_status expected) {
    struct nx_boot_args args, before;
    memset(&args, 0xa5, sizeof(args)); memcpy(&before, &args, sizeof(args));
    assert(nx_boot_args_build(&input, &args) == expected);
    assert(!memcmp(&before, &args, sizeof(args))); ++refusals;
}
int main(void) {
    struct nx_boot_args args;
    struct nx_boot_input input = fixture();
    assert(nx_boot_args_build(&input, &args) == NX_BOOT_OK);
    assert(args.revision == 2 && args.version == 2);
    assert(args.top_of_kernel_data == 0x882406000ULL);
    assert(args.device_tree == input.virtual_base + (input.tree.base - input.physical_base) && args.device_tree_bytes == 4096);
    assert(args.physical_base == input.physical_base && args.memory_size_actual == input.memory_size_actual);
    assert(!strcmp(args.command_line, (const char *)input.command_line));
    input = fixture(); input.tree.base = input.kernel.base; rejects(input, NX_BOOT_COLLISION);
    input = fixture(); input.arguments.base = 0x884000000ULL; rejects(input, NX_BOOT_COLLISION);
    input = fixture(); input.tree.base = 0x8af700000ULL; rejects(input, NX_BOOT_UNAVAILABLE);
    input = fixture(); input.kernel.base = 0x8af6ff000ULL; rejects(input, NX_BOOT_UNAVAILABLE);
    input = fixture(); input.arguments.bytes = 32; rejects(input, NX_BOOT_RANGE);
    input = fixture(); input.tree.bytes = UINT64_MAX; rejects(input, NX_BOOT_RANGE);
    input = fixture(); input.physical_base = UINT64_MAX - 4095; rejects(input, NX_BOOT_RANGE);
    input = fixture(); input.virtual_base = UINT64_MAX - 4095; rejects(input, NX_BOOT_RANGE);
    input = fixture(); input.memory_size_actual = input.memory_size + 1; rejects(input, NX_BOOT_RANGE);
    input = fixture(); input.command_bytes = 0; rejects(input, NX_BOOT_COMMAND);
    input = fixture(); input.command_bytes--; rejects(input, NX_BOOT_COMMAND);
    input = fixture(); input.command_line = (const uint8_t *)"x\0x"; input.command_bytes = 4;
    rejects(input, NX_BOOT_COMMAND);
    input = fixture(); input.command_line = (const uint8_t *)"x\nx"; input.command_bytes = 4;
    rejects(input, NX_BOOT_COMMAND);
    char full[1025]; memset(full, 'x', sizeof(full)); full[1024] = 0;
    input = fixture(); input.command_line = (uint8_t *)full; input.command_bytes = 1025;
    rejects(input, NX_BOOT_COMMAND);
    full[1023] = 0; input.command_bytes = 1024;
    assert(nx_boot_args_build(&input, &args) == NX_BOOT_OK && args.command_line[1023] == 0);
    input = fixture(); input.video = (struct nx_boot_video){0xe3940000, 1, 4464, 1116, 2480, 32};
    assert(nx_boot_args_build(&input, &args) == NX_BOOT_OK && args.video.width == 1116);
    input.video.rowbytes = 1; rejects(input, NX_BOOT_VIDEO);
    input = fixture(); input.video.height = 1; rejects(input, NX_BOOT_VIDEO);
    input = fixture(); input.available_count = 129; rejects(input, NX_BOOT_INPUT);
    input = fixture(); input.available = 0; rejects(input, NX_BOOT_INPUT);
    printf("NX769J boot_args ABI and high-RAM layout passed; %u refusals preserve output\n", refusals);
    return 0;
}
