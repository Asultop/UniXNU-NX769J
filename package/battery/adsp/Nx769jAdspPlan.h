// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026, UniXNU contributors. All rights reserved.
// NX769J split firmware. All addresses are numbers. No allocation, I/O or DSP access.
#ifndef NX769J_ADSP_PLAN_H
#define NX769J_ADSP_PLAN_H
#include <stddef.h>
#include <stdint.h>

#define NX_ADSP_BASE 0x9df00000u
#define NX_ADSP_SIZE 0x04080000u
#define NX_ADSP_DTB_BASE 0x9de80000u
#define NX_ADSP_DTB_SIZE 0x00080000u

enum {
    NxAdspPrograms = 57, NxAdspDtbPrograms = 3,
    NxAdspHeaderBytes = 52 + 32 * NxAdspPrograms,
    NxAdspDtbHeaderBytes = 52 + 32 * NxAdspDtbPrograms,
    NxAdspHashBytes = 6488, NxAdspDtbHashBytes = 3896,
    NxAdspConfigBytes = 56464
};

typedef enum {
    NxAdspOk, NxAdspNull, NxAdspBadName, NxAdspBadFamily, NxAdspTruncated,
    NxAdspBadElf, NxAdspBadHeader, NxAdspBadSentinel, NxAdspBadHash,
    NxAdspBadLoad, NxAdspOverflow, NxAdspOutside, NxAdspOverlap,
    NxAdspBadLayout, NxAdspBadBss, NxAdspBadPieces, NxAdspBadMetadata, NxAdspBadConfig
} NxAdspError;

// Entry i describes bNN with NN = i. file_offset is the logical ELF offset.
// A nonempty piece always starts at byte zero in its own file.
typedef struct {
    uint32_t address, file_offset, file_size, memory_size, flags, virtual_address;
    uint8_t program, bss_only;
} NxAdspItem;

typedef struct {
    NxAdspItem items[NxAdspPrograms];
    uint32_t count, load_segments, files, bss_files, last_load_program;
    uint32_t family; // Geometry mask. 1 stock, 2 HyperOS4, 3 shared DTB prefix.
    uint32_t base, length, image_end; // Reservation and exclusive last load end.
    uint64_t loaded_bytes, zero_bytes; // PT_LOAD only. Excludes gaps.
} NxAdspPlan;

static inline uint16_t nx_adsp_le16(const uint8_t *p) {
    return (uint16_t)(p[0] | (uint16_t)p[1] << 8);
}
static inline uint32_t nx_adsp_le32(const uint8_t *p) {
    return nx_adsp_le16(p) | (uint32_t)nx_adsp_le16(p + 2) << 16;
}
static inline int nx_adsp_name(const char *s, const char *expected) {
    while (*expected && *s == *expected) { ++s; ++expected; }
    return *s == *expected;
}
static inline void nx_adsp_clear(NxAdspPlan *plan) {
    unsigned char *p = (unsigned char *)plan;
    for (size_t i = 0; i < sizeof(*plan); ++i) p[i] = 0;
}

// Read exactly the ELF32 prefix of an already identified MDT or the entire b00.
// Check the table bounds before touching a program header. All additions below
// use a wider type or a previously checked 32-bit extent.
static inline NxAdspError nx_adsp_geometry(const char *name, const uint8_t *elf,
                                           size_t bytes, NxAdspPlan *plan) {
    if (!name || !elf) return NxAdspNull;
    const int dtb = nx_adsp_name(name, "adsp_dtb");
    if (!dtb && !nx_adsp_name(name, "adsp")) return NxAdspBadName;
    const uint32_t base = dtb ? NX_ADSP_DTB_BASE : NX_ADSP_BASE;
    const uint32_t length = dtb ? NX_ADSP_DTB_SIZE : NX_ADSP_SIZE;
    const uint32_t count = dtb ? NxAdspDtbPrograms : NxAdspPrograms;
    const uint32_t header = 52 + 32 * count;
    if (bytes < header) return NxAdspTruncated;
    if (bytes != header) return NxAdspBadHeader;
    if (nx_adsp_le32(elf) != 0x464c457fu || nx_adsp_le32(elf + 4) != 0x00010101u ||
        nx_adsp_le32(elf + 8) || nx_adsp_le32(elf + 12) || nx_adsp_le16(elf + 16) != 2 ||
        nx_adsp_le16(elf + 18) != (dtb ? 1 : 164) || nx_adsp_le32(elf + 20) != 1 ||
        nx_adsp_le32(elf + 24) != base || nx_adsp_le32(elf + 36) != (dtb ? 5u : 0x73u))
        return NxAdspBadElf;
    if (nx_adsp_le32(elf + 28) != 52 || nx_adsp_le32(elf + 32) || nx_adsp_le16(elf + 40) != 52 ||
        nx_adsp_le16(elf + 42) != 32 || nx_adsp_le16(elf + 44) != count ||
        nx_adsp_le16(elf + 46) || nx_adsp_le32(elf + 48)) return NxAdspBadHeader;

    uint32_t file_end = 0, memory_end = base;
    for (uint32_t i = 0; i < count; ++i) {
        const uint8_t *p = elf + 52 + i * 32;
        const uint32_t type = nx_adsp_le32(p), offset = nx_adsp_le32(p + 4);
        const uint32_t va = nx_adsp_le32(p + 8), pa = nx_adsp_le32(p + 12);
        const uint32_t size = nx_adsp_le32(p + 16), memory = nx_adsp_le32(p + 20);
        const uint32_t flags = nx_adsp_le32(p + 24), align = nx_adsp_le32(p + 28);
        if (size > UINT32_MAX - offset || memory > UINT32_MAX - pa || memory > UINT32_MAX - va)
            return NxAdspOverflow;
        if (offset < file_end) return NxAdspOverlap;
        if (i == 0) {
            if (type || offset || va || pa || size != header || memory || flags != 0x07000000u || align)
                return NxAdspBadSentinel;
        } else if (i == count - 1) {
            // The logical ELF has padding here. The MDT packs this piece directly after b00.
            const uint32_t hash = dtb ? NxAdspDtbHashBytes : NxAdspHashBytes;
            if (type || va || pa || size != hash || memory != hash || flags != 0x02000000u ||
                align != 4096 || (offset & 4095u) ||
                (dtb ? offset != 0xe000u : offset - file_end != 4096)) return NxAdspBadHash;
        } else {
            if (type != 1 || !memory || size > memory) return NxAdspBadLoad;
            if (pa < base || pa >= base + length || memory > base + length - pa) return NxAdspOutside;
            if (pa < memory_end) return NxAdspOverlap;
            if (dtb) {
                if (pa != base || va != base || offset != header || align != 1 || flags != 0x09000007u ||
                    size != NxAdspConfigBytes || memory != size) return NxAdspBadConfig;
            } else {
                if (flags < 0x08000004u || flags > 0x08000007u || align != 4096 ||
                    ((offset ^ pa) & 4095u) || ((offset ^ va) & 4095u)) return NxAdspBadLoad;
                // b15 follows b14 within a page. b25 occupies memory only and
                // shares the next file offset with b26. No gap contributes BSS.
                const uint64_t next_file = i == 1 ? 0x4000u : i == 15 ? file_end :
                    ((uint64_t)file_end + 4095u) & ~UINT64_C(4095);
                const uint32_t next_pa = i == 15 ? memory_end : (memory_end + 4095u) & ~4095u;
                if (offset != next_file || pa != next_pa) return NxAdspBadLayout;
                if ((!size) != (i == 25 || i == 55) ||
                    (i == 25 && (pa != 0x9f6f1000u || memory != 0x8b5000u || offset != 0xc8d000u)))
                    return NxAdspBadBss;
                for (uint32_t j = 1; j < i; ++j) {
                    const NxAdspItem *other = &plan->items[j];
                    if (va < other->virtual_address + other->memory_size && other->virtual_address < va + memory)
                        return NxAdspOverlap;
                }
            }
            ++plan->load_segments;
            memory_end = pa + memory;
            plan->loaded_bytes += size;
            plan->zero_bytes += memory - size;
            if (!size) ++plan->bss_files;
        }
        NxAdspItem *item = &plan->items[i];
        item->address = pa;
        item->virtual_address = va;
        item->file_offset = offset;
        item->file_size = size;
        item->memory_size = memory;
        item->flags = flags;
        item->program = (uint8_t)i;
        item->bss_only = (uint8_t)(size == 0);
        if (size) ++plan->files;
        file_end = offset + size;
    }

    if (dtb) {
        plan->family = 3; // Both DTB loads stop at 0x9de8dc90, inside the reservation.
    } else {
        const uint32_t bss = plan->items[55].address;
        if (memory_end != base + length) return NxAdspBadBss;
        if (bss == 0xa0e19000u && plan->items[56].file_offset == 0x1736000u &&
            plan->loaded_bytes == 24215265 && plan->zero_bytes == 43412688) plan->family = 1;
        else if (bss == 0xa0e1b000u && plan->items[56].file_offset == 0x1738000u &&
                 plan->loaded_bytes == 24231064 && plan->zero_bytes == 43396913) plan->family = 2;
        else return NxAdspBadFamily;
    }
    plan->count = count;
    plan->last_load_program = count - 2;
    plan->base = base;
    plan->length = length;
    plan->image_end = memory_end;
    return NxAdspOk;
}

// The caller owns one reusable plan. Any error clears it, including on reuse.
static inline NxAdspError nx_adsp_parse(const char *name, const uint8_t *elf, size_t bytes,
                                        NxAdspPlan *plan) {
    if (!plan) return NxAdspNull;
    nx_adsp_clear(plan);
    const NxAdspError error = nx_adsp_geometry(name, elf, bytes, plan);
    if (error != NxAdspOk) nx_adsp_clear(plan);
    return error;
}

// family is the single common match from the full MDT digests in nx_modem::Reader.
static inline int nx_adsp_matches_family(const NxAdspPlan *plan, unsigned family) {
    return plan && (family == 1 || family == 2) && (plan->family & family) != 0;
}

#ifdef __cplusplus
namespace nx769j_adsp {
using Item = NxAdspItem;
using Plan = NxAdspPlan;
constexpr uint32_t MaxPrograms = NxAdspPrograms, AdspHeaderBytes = NxAdspHeaderBytes;
constexpr uint32_t DtbHeaderBytes = NxAdspDtbHeaderBytes, MaxHeaderBytes = AdspHeaderBytes;
constexpr uint32_t AdspBase = NX_ADSP_BASE, AdspSize = NX_ADSP_SIZE;
constexpr uint32_t DtbBase = NX_ADSP_DTB_BASE, DtbSize = NX_ADSP_DTB_SIZE;
enum class Error : uint8_t {
    None = NxAdspOk, Null = NxAdspNull, BadName = NxAdspBadName, BadFamily = NxAdspBadFamily,
    Truncated = NxAdspTruncated, BadElf = NxAdspBadElf, BadHeader = NxAdspBadHeader,
    BadSentinel = NxAdspBadSentinel, BadHash = NxAdspBadHash, BadLoad = NxAdspBadLoad,
    Overflow = NxAdspOverflow, Outside = NxAdspOutside, Overlap = NxAdspOverlap,
    BadLayout = NxAdspBadLayout, BadBss = NxAdspBadBss, BadPieces = NxAdspBadPieces,
    BadMetadata = NxAdspBadMetadata, BadConfig = NxAdspBadConfig
};
inline Error parse(const char *name, const uint8_t *elf, size_t bytes, Plan &out) {
    return static_cast<Error>(nx_adsp_parse(name, elf, bytes, &out));
}
inline bool matchesFamily(const Plan &plan, unsigned family) {
    return nx_adsp_matches_family(&plan, family) != 0;
}
} // namespace nx769j_adsp
#endif
#endif
