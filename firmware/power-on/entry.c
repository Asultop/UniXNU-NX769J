/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include <libfdt.h>
#include <string.h>
#include "Nx769jBootLayout.h"

_Static_assert(__builtin_offsetof(struct nx_boot_info, entry_sctlr) == NX_ENTRY_SCTLR_OFFSET, "SCTLR offset");
_Static_assert(__builtin_offsetof(struct nx_boot_info, fat_tag) == 144, "FAT tag offset");
_Static_assert(__builtin_offsetof(struct nx_boot_info, xnup) == 160, "XNUP extension offset");
_Static_assert(sizeof(struct nx_boot_info) <= NX_ENTRY_TIME_OFFSET, "preserve Android handoff");
_Static_assert(sizeof(struct nx_entry_time) == 64 && !(NX_ENTRY_TIME_OFFSET & 15) &&
               NX_INFO + NX_ENTRY_TIME_OFFSET + sizeof(struct nx_entry_time) <= NX_ENTRY,
               "entry observations must fit the reserved info page");

extern void nx_mark_stage(unsigned stage);
extern uint32_t nx_move_crc_blocks(uintptr_t src, uintptr_t dst, size_t bytes);

_Static_assert(NX_INFO < NX_ENTRY && NX_ENTRY < NX_SHIM && NX_SHIM < NX_FAT &&
               !(NX_INFO & 63) && !(NX_BASE & 63) && !(NX_ABL_GZIP_OFFSET & 63) &&
               NX_ABL_GZIP_OFFSET >= 64, "the kernel prefix must end below the live entry");

static int overlaps(uint64_t a, uint64_t n, uint64_t b, uint64_t m)
{
    return n && m && (a <= b ? b - a < n : a - b < m);
}

static int board_uses(uint64_t base, uint64_t size, uint64_t bundle_end)
{
    /* SEC, stack and FV scratch occupy this range below the kernel. */
    return overlaps(base, size, NX_FD_ADDRESS, bundle_end - NX_FD_ADDRESS);
}

static int check_memory(const void *fdt, uint64_t bundle_end)
{
    int memory = fdt_path_offset(fdt, "/memory");
    int reserved = fdt_path_offset(fdt, "/reserved-memory");
    int len, node, count = fdt_num_mem_rsv(fdt);
    const fdt64_t *reg;
    int covered = 0;
    if (memory < 0 || reserved < 0 || count < 0 ||
        fdt_address_cells(fdt, 0) != 2 || fdt_size_cells(fdt, 0) != 2 ||
        fdt_address_cells(fdt, reserved) != 2 || fdt_size_cells(fdt, reserved) != 2 ||
        !fdt_getprop(fdt, reserved, "ranges", &len) || len != 0) return 0;
    reg = fdt_getprop(fdt, memory, "reg", &len);
    if (!reg || len <= 0 || len % 16) return 0;
    for (int i = 0; i < len / 8; i += 2) {
        uint64_t base = fdt64_ld(reg+i), size = fdt64_ld(reg+i+1);
        if (base <= NX_FD_ADDRESS && (uint64_t)NX_LIMIT - base <= size) covered = 1;
    }
    if (!covered) return 0;
    for (int i = 0; i < count; i++) {
        uint64_t base, size;
        if (fdt_get_mem_rsv(fdt, i, &base, &size) || board_uses(base, size, bundle_end)) return 0;
    }
    fdt_for_each_subnode(node, fdt, reserved) {
        reg = fdt_getprop(fdt, node, "reg", &len);
        if (!reg) continue;
        if (len <= 0 || len % 16) return 0;
        for (int i = 0; i < len / 8; i += 2)
            if (board_uses(fdt64_ld(reg+i), fdt64_ld(reg+i+1), bundle_end)) return 0;
    }
    return node == -FDT_ERR_NOTFOUND;
}

static uint64_t address(const void *fdt, int node, const char *name)
{
    int len;
    const void *p = fdt_getprop(fdt, node, name, &len);
    if (!p) return 0;
    if (len == 4) return fdt32_ld(p);
    if (len == 8) return fdt64_ld(p);
    return 0;
}

/* Continue the IEEE CRC from a completed segment. A recovery suffix can
 * begin on an odd byte even though ABL aligns the full initrd. */
static uint32_t crc32_extend(uint32_t previous, const void *buf, size_t bytes)
{
    const uint8_t *p = buf;
    uint32_t crc = ~previous;
    while (bytes && ((uintptr_t)p & 7)) {
        __asm__("crc32b %w0, %w0, %w1" : "+r"(crc) : "r"(*p++));
        --bytes;
    }
    // Load an aligned group before folding it into the same IEEE CRC
    // stream. Keep the exact eight-byte and byte tails for the FDT and
    // Android ramdisk. There is no padding read beyond the advertised end.
#pragma clang loop unroll_count(4)
    while (bytes >= 32) {
        uint64_t words[4];
        __builtin_memcpy(words, __builtin_assume_aligned(p, 8), sizeof(words));
        __asm__("crc32x %w0, %w0, %1\n"
                "crc32x %w0, %w0, %2\n"
                "crc32x %w0, %w0, %3\n"
                "crc32x %w0, %w0, %4"
                : "+&r"(crc) : "r"(words[0]), "r"(words[1]), "r"(words[2]), "r"(words[3]));
        p += sizeof(words);
        bytes -= sizeof(words);
    }
    while (bytes >= 8) {
        uint64_t word;
        __builtin_memcpy(&word, __builtin_assume_aligned(p, 8), sizeof(word));
        __asm__("crc32x %w0, %w0, %1" : "+r"(crc) : "r"(word));
        p += 8;
        bytes -= 8;
    }
    while (bytes--) {
        __asm__("crc32b %w0, %w0, %w1" : "+r"(crc) : "r"(*p++));
    }
    return ~crc;
}

static uint32_t crc32(const void *buf, size_t bytes)
{
    return crc32_extend(0, buf, bytes);
}

/* Return the first uncopied destination byte, or NULL on rejection. The
 * caller keeps the original FDT in x19 until validation succeeds. */
void *validate_abl(void *fdt, unsigned long long el, uintptr_t base)
{
    struct nx_boot_info *info = (void *)(uintptr_t)(base + NX_INFO);
    uint64_t packed = *(const uint64_t *)(base + 16);
    size_t file_size = info->file_size;
    uint64_t fat_bytes = packed - NX_FAT;
    uint64_t phys = (uintptr_t)fdt, size, start, end;
    int chosen;
    if (info->signature != NX_SIGNATURE || file_size < 64 || file_size > NX_INFO || (el != 4 && el != 8)) return NULL;
    if (!nx_valid_fat((const unsigned char *)(base + NX_FAT), fat_bytes) ||
        (fat_bytes == NX_FAT_LARGE && memcmp(info->fat_tag, NX_FAT_TAG, sizeof(info->fat_tag)))) return NULL;
    uint64_t control;
    if (el == 8) __asm__("mrs %0, sctlr_el2" : "=r"(control));
    else __asm__("mrs %0, sctlr_el1" : "=r"(control));
    if (control & 5) return NULL;
    info->entry_sctlr = control;
    nx_mark_stage(4);
    size = fdt_totalsize(fdt);
    if (size < 40 || size > 0x200000 || size > NX_LIMIT - phys ||
        fdt_check_full(fdt, size)) return NULL;
    nx_mark_stage(5);
    if (!check_memory(fdt, base + packed)) return NULL;
    nx_mark_stage(6);
    chosen = fdt_path_offset(fdt, "/chosen");
    if (chosen < 0) return NULL;
    start = address(fdt, chosen, "linux,initrd-start");
    end = address(fdt, chosen, "linux,initrd-end");
    if ((start & 7) || start < base + packed || end <= start || end > NX_LIMIT ||
        overlaps(start, end-start, phys, size)) return NULL;
    nx_mark_stage(7);
    info->xnup = info->xnup_size = info->xnup_crc = 0;
    size_t checked = 0;
    uint32_t android_crc = 0;
    /* Dual boot. ABL concatenates vendor, generic and optional recovery data.
     * Only the raw XNUP prefix belongs to the resident loader. Advance the
     * live Android start in place without moving any Android or TWRP bytes. */
    if (fat_bytes == NX_FAT_LEGACY && end-start >= 8 &&
        *(const uint32_t *)(uintptr_t)start == 0x50554e58U) {
        uint64_t length = 8ULL + *(const uint32_t *)(uintptr_t)(start + 4);
        int cells;
        unsigned char *field = (unsigned char *)fdt_getprop(fdt, chosen, "linux,initrd-start", &cells);
        const size_t android_bytes = 8815839;
        if (!field || (cells != 4 && cells != 8) || (length & 7) ||
            length > 95900000 || length > end-start || end-start-length < android_bytes)
            return NULL;
        android_crc = crc32((const void *)(uintptr_t)(start+length), android_bytes);
        if (android_crc != 0x315df825U) return NULL;
        checked = android_bytes;
        info->xnup = start;
        info->xnup_size = length;
        info->xnup_crc = crc32((const void *)(uintptr_t)start, length);
        start += length;
        for (int i=0; i<cells; ++i) field[cells-1-i] = (unsigned char)(start >> (8*i));
        if (address(fdt, chosen, "linux,initrd-start") != start) return NULL;
    }
    info->fdt = phys;
    info->fdt_size = size;
    info->initrd = start;
    info->initrd_size = end-start;
    info->fdt_crc = crc32(fdt, size);
    // Only the non-overlapping FDT and boot info changed above. Reuse the
    // checked Android bytes exactly once and still cover any trailing data.
    if (checked < end-start)
        android_crc = crc32_extend(android_crc, (const void *)(uintptr_t)(start+checked), end-start-checked);
    info->initrd_crc = android_crc;
    info->entry_el = el;
    /* No rejecting path remains. The checked kernel ends at or below
     * base + NX_INFO. Its downward copy cannot touch the live boot info,
     * stack, code, FDT or initrd. Leave the partial block for the detached
     * loop, but checksum only its exact file bytes here. */
    size_t moved = 0;
    uint32_t kernel_crc = 0;
    if (base == NX_BASE + NX_ABL_GZIP_OFFSET) {
        moved = file_size & ~(size_t)63;
        kernel_crc = nx_move_crc_blocks(base, NX_BASE, moved);
    }
    info->kernel_crc = crc32_extend(kernel_crc, (const void *)(base + moved), file_size - moved);
    nx_mark_stage(8);
    return (void *)((uintptr_t)NX_BASE + moved);
}
