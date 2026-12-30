// SPDX-License-Identifier: BSD-2-Clause-Patent
// XNU 12377 arm64 boot_args ABI. Physical allocations are supplied by the loader.
#ifndef NX769J_BOOT_ARGS_H
#define NX769J_BOOT_ARGS_H
#include <stddef.h>
#include <stdint.h>

#define NX_BOOT_LINE_BYTES 1024u
struct nx_boot_video {
    uint64_t base, display, rowbytes, width, height, depth;
};
struct nx_boot_args {
    uint16_t revision, version;
    uint64_t virtual_base, physical_base, memory_size, top_of_kernel_data;
    struct nx_boot_video video;
    uint32_t machine_type;
    uint64_t device_tree;
    uint32_t device_tree_bytes;
    char command_line[NX_BOOT_LINE_BYTES];
    uint64_t boot_flags, memory_size_actual;
};
_Static_assert(offsetof(struct nx_boot_args, command_line) == 108, "XNU command line ABI");
_Static_assert(offsetof(struct nx_boot_args, boot_flags) == 1136, "XNU boot flags ABI");
_Static_assert(offsetof(struct nx_boot_args, memory_size_actual) == 1144, "XNU memory ABI");
_Static_assert(sizeof(struct nx_boot_args) == 1152, "XNU boot_args ABI");

struct nx_boot_span { uint64_t base, bytes; };
struct nx_boot_input {
    uint64_t virtual_base, physical_base, memory_size, memory_size_actual;
    struct nx_boot_span kernel, ramdisk, tree, arguments;
    struct nx_boot_video video;
    uint64_t boot_flags;
    const uint8_t *command_line;
    size_t command_bytes; // Includes exactly one terminating NUL.
    const struct nx_boot_span *available, *reserved;
    size_t available_count, reserved_count;
    const struct nx_boot_span *extras;
    size_t extra_count;
};
enum nx_boot_status {
    NX_BOOT_OK = 0, NX_BOOT_INPUT, NX_BOOT_RANGE, NX_BOOT_COLLISION,
    NX_BOOT_UNAVAILABLE, NX_BOOT_COMMAND, NX_BOOT_VIDEO
};
static inline int nx_boot_span_valid(struct nx_boot_span s) {
    return s.bytes && s.bytes <= UINT64_MAX - s.base;
}
static inline int nx_boot_inside(struct nx_boot_span outer, struct nx_boot_span inner) {
    return nx_boot_span_valid(outer) && nx_boot_span_valid(inner) && inner.base >= outer.base &&
           inner.base - outer.base <= outer.bytes && inner.bytes <= outer.bytes - (inner.base - outer.base);
}
static inline int nx_boot_intersect(struct nx_boot_span a, struct nx_boot_span b) {
    return a.base < b.base + b.bytes && b.base < a.base + a.bytes;
}

// Available ranges must be loader-owned DRAM allocations from a current map.
// Reserved ranges include the payload, resident EFI allocations and shared pages.
// Their provenance and lifetime remain the platform allocator's responsibility.
static inline enum nx_boot_status nx_boot_args_build(const struct nx_boot_input *input,
                                                     struct nx_boot_args *out) {
    struct nx_boot_args result;
    struct nx_boot_span objects[8], window;
    uint64_t top = 0;
    size_t i, j;
    if (!input || !out || !input->available || !input->available_count ||
        input->available_count > 128 || input->reserved_count > 128 ||
        (input->reserved_count && !input->reserved) || input->extra_count > 4 ||
        (input->extra_count && !input->extras)) return NX_BOOT_INPUT;
    window.base = input->physical_base; window.bytes = input->memory_size;
    if (!nx_boot_span_valid(window) || (window.base & 4095) || (window.bytes & 4095) ||
        (input->virtual_base & 4095) || !input->memory_size_actual ||
        input->memory_size_actual > window.bytes ||
        window.bytes > UINT64_MAX - input->virtual_base) return NX_BOOT_RANGE;
    if (!input->command_line || !input->command_bytes || input->command_bytes > NX_BOOT_LINE_BYTES ||
        input->command_line[input->command_bytes - 1]) return NX_BOOT_COMMAND;
    for (i = 0; i + 1 < input->command_bytes; ++i)
        if (!input->command_line[i] || input->command_line[i] == '\n' || input->command_line[i] == '\r')
            return NX_BOOT_COMMAND;
    for (i = 0; i < input->available_count; ++i) {
        if (!nx_boot_span_valid(input->available[i])) return NX_BOOT_RANGE;
        for (j = 0; j < i; ++j)
            if (nx_boot_intersect(input->available[i], input->available[j])) return NX_BOOT_COLLISION;
    }
    for (i = 0; i < input->reserved_count; ++i)
        if (!nx_boot_span_valid(input->reserved[i])) return NX_BOOT_RANGE;
    objects[0] = input->kernel; objects[1] = input->ramdisk;
    objects[2] = input->tree; objects[3] = input->arguments;
    for (i = 0; i < input->extra_count; ++i) objects[4+i] = input->extras[i];
    if (input->arguments.bytes < sizeof(result) || input->tree.bytes > UINT32_MAX) return NX_BOOT_RANGE;
    for (i = 0; i < 4 + input->extra_count; ++i) {
        unsigned owned = 0;
        if (i == 1 && !objects[i].bytes) continue; // No ramdisk in a kernel-only diagnostic.
        if (!nx_boot_inside(window, objects[i]) || (objects[i].base & 4095)) return NX_BOOT_RANGE;
        for (j = 0; j < input->available_count; ++j)
            if (nx_boot_inside(input->available[j], objects[i])) owned = 1;
        if (!owned) return NX_BOOT_UNAVAILABLE;
        for (j = 0; j < input->reserved_count; ++j)
            if (nx_boot_intersect(objects[i], input->reserved[j])) return NX_BOOT_COLLISION;
        for (j = 0; j < i; ++j)
            if (objects[j].bytes && nx_boot_intersect(objects[i], objects[j])) return NX_BOOT_COLLISION;
        if (objects[i].base + objects[i].bytes > top) top = objects[i].base + objects[i].bytes;
    }
    if (top > UINT64_MAX - 4095) return NX_BOOT_RANGE;
    top = (top + 4095) & ~(uint64_t)4095;
    if (top - window.base > window.bytes) return NX_BOOT_RANGE;
    if (input->video.base || input->video.width || input->video.height || input->video.rowbytes) {
        const uint64_t bits = input->video.depth & 255;
        if (!input->video.base || !input->video.width || !input->video.height ||
            (bits != 16 && bits != 32) || input->video.width > UINT64_MAX / (bits / 8) ||
            input->video.rowbytes < input->video.width * (bits / 8) ||
            input->video.height > UINT64_MAX / input->video.rowbytes ||
            input->video.rowbytes * input->video.height > UINT64_MAX - input->video.base)
            return NX_BOOT_VIDEO;
    }
    // Clear padding as well as fields. No destination byte changes on refusal.
    for (i = 0; i < sizeof(result); ++i) ((uint8_t *)&result)[i] = 0;
    result.revision = 2; result.version = 2;
    result.virtual_base = input->virtual_base; result.physical_base = input->physical_base;
    result.memory_size = input->memory_size; result.memory_size_actual = input->memory_size_actual;
    result.top_of_kernel_data = top; result.video = input->video;
    result.device_tree = input->virtual_base + (input->tree.base - input->physical_base);
    result.device_tree_bytes = (uint32_t)input->tree.bytes;
    result.boot_flags = input->boot_flags;
    for (i = 0; i < input->command_bytes; ++i) result.command_line[i] = (char)input->command_line[i];
    for (i = 0; i < sizeof(result); ++i) ((uint8_t *)out)[i] = ((const uint8_t *)&result)[i];
    return NX_BOOT_OK;
}
#endif
