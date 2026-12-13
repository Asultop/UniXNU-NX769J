/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include <libfdt.h>
#include <string.h>
#include "Nx769jBootLayout.h"

_Static_assert(__builtin_offsetof(struct nx_boot_info, entry_sctlr) == NX_ENTRY_SCTLR_OFFSET, "SCTLR offset");
_Static_assert(__builtin_offsetof(struct nx_boot_info, fat_tag) == 144, "FAT tag offset");

extern void nx_mark_stage(unsigned stage);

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

/* SM8650 implements the Arm CRC32 extension. Inputs are eight-byte aligned. */
static uint32_t crc32(const void *buf, size_t bytes)
{
    const uint8_t *p = buf;
    uint32_t crc = ~0u;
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

void *validate_abl(void *fdt, unsigned long long el, uintptr_t base)
{
    struct nx_boot_info *info = (void *)(uintptr_t)(base + NX_INFO);
    uint64_t packed = *(const uint64_t *)(base + 16);
    uint64_t fat_bytes = packed - NX_FAT;
    uint64_t phys = (uintptr_t)fdt, size, start, end;
    int chosen;
    if (info->signature != NX_SIGNATURE || info->file_size < 64 || info->file_size > NX_INFO || (el != 4 && el != 8)) return NULL;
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
    info->fdt = phys;
    info->fdt_size = size;
    info->initrd = start;
    info->initrd_size = end-start;
    info->kernel_crc = crc32((const void *)base, info->file_size);
    info->fdt_crc = crc32(fdt, size);
    info->initrd_crc = crc32((const void *)(uintptr_t)start, end-start);
    info->entry_el = el;
    nx_mark_stage(8);
    return fdt;
}
