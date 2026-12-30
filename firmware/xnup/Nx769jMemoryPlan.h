// SPDX-License-Identifier: BSD-2-Clause-Patent
// Complement of explicitly donated DRAM allocations within a managed window.
#ifndef NX769J_MEMORY_PLAN_H
#define NX769J_MEMORY_PLAN_H
#include "Nx769jBootArgs.h"
#include "Nx769jAdt.h"
#define NX_MEMORY_SLOTS 64u
struct nx_memory_plan {
    uint64_t usable;
    uint32_t count;
    struct nx_boot_span excluded[NX_MEMORY_SLOTS];
};
static inline int nx_memory_plan_build(struct nx_boot_span window,
    const struct nx_boot_span *owned, size_t count, struct nx_memory_plan *out) {
    struct nx_memory_plan result = {0};
    struct nx_boot_span sorted[64];
    uint64_t cursor;
    size_t i, j;
    if (!out || !owned || !count || count > 64 || !nx_boot_span_valid(window) ||
        (window.base & 4095) || (window.bytes & 4095)) return 0;
    for (i = 0; i < count; ++i) {
        if (!nx_boot_inside(window, owned[i]) || (owned[i].base & 4095) || (owned[i].bytes & 4095)) return 0;
        sorted[i] = owned[i];
        for (j = i; j && sorted[j].base < sorted[j - 1].base; --j) {
            struct nx_boot_span temp = sorted[j]; sorted[j] = sorted[j - 1]; sorted[j - 1] = temp;
        }
    }
    cursor = window.base;
    for (i = 0; i < count; ++i) {
        if (sorted[i].base < cursor) return 0;
        if (sorted[i].base != cursor) {
            if (result.count == NX_MEMORY_SLOTS) return 0;
            result.excluded[result.count++] = (struct nx_boot_span){cursor, sorted[i].base - cursor};
        }
        result.usable += sorted[i].bytes;
        cursor = sorted[i].base + sorted[i].bytes;
    }
    if (cursor != window.base + window.bytes) {
        if (result.count == NX_MEMORY_SLOTS) return 0;
        result.excluded[result.count++] = (struct nx_boot_span){cursor, window.base + window.bytes - cursor};
    }
    *out = result;
    return 1;
}
static inline void nx_memory_u64(uint8_t *out, uint64_t value) {
    unsigned i; for (i = 0; i < 8; ++i) out[i] = (uint8_t)(value >> (8 * i));
}
static inline uint64_t nx_memory_read64(const uint8_t *p) {
    return nx_xnup_u32(p) | (uint64_t)nx_xnup_u32(p + 4) << 32;
}
// Template is updated only after validating the complete supplied allocation set.
// Outside-memory adoption stays disabled while resident EFI keeps the DXE heap.
static inline int nx_memory_apply(uint8_t *tree, size_t bytes, struct nx_boot_span window,
    const struct nx_boot_span *owned, size_t count, struct nx_memory_plan *out) {
    struct nx_adt_view view;
    struct nx_memory_plan plan;
    uint8_t *excluded, *outside;
    unsigned i;
    if (!out || !nx_adt_inspect(tree, bytes, &view) || !nx_adt_nx769j(&view) ||
        !nx_memory_plan_build(window, owned, count, &plan)) return 0;
    excluded = tree + (view.excluded.value - tree);
    outside = tree + (view.outside.value - tree);
    for (i = 0; i < 1024; ++i) excluded[i] = outside[i] = 0;
    for (i = 0; i < plan.count; ++i) {
        nx_memory_u64(excluded + i * 16, plan.excluded[i].base);
        nx_memory_u64(excluded + i * 16 + 8, plan.excluded[i].bytes);
    }
    // Read back the wire representation independently of the plan storage.
    for (i = 0; i < plan.count; ++i)
        if (nx_memory_read64(excluded + i * 16) != plan.excluded[i].base ||
            nx_memory_read64(excluded + i * 16 + 8) != plan.excluded[i].bytes) return 0;
    *out = plan;
    return 1;
}
#endif
