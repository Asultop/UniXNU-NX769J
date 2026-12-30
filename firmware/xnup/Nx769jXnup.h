// SPDX-License-Identifier: BSD-2-Clause-Patent
// Bounded XNUP directory reader shared by the resident loader and host tests.
#ifndef NX769J_XNUP_H
#define NX769J_XNUP_H
#include <stddef.h>
#include <stdint.h>

#define NX_XNUP_MAX_ENTRIES 32u
struct nx_xnup_entry {
    char name[16];
    const uint8_t *data;
    uint32_t size;
};
struct nx_xnup_directory {
    uint32_t count;
    struct nx_xnup_entry entries[NX_XNUP_MAX_ENTRIES];
};

static inline uint32_t nx_xnup_u32(const uint8_t *p) {
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 |
           (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}
static inline int nx_xnup_name_equal(const char *a, const char *b) {
    unsigned i;
    for (i = 0; i < 16; ++i) {
        if (a[i] != b[i]) return 0;
        if (!a[i]) return 1;
    }
    return 0;
}

// Caller supplies a stable byte buffer and its actual mapped length.
// Never expose a partially parsed directory on a rejected input.
static inline int nx_xnup_parse(const uint8_t *blob, size_t bytes, size_t limit,
                                struct nx_xnup_directory *out) {
    size_t at = 8;
    uint32_t count = 0;
    if (!out) return 0;
    out->count = 0;
    if (!blob || bytes < 8 || bytes > limit ||
        nx_xnup_u32(blob) != 0x50554e58u ||
        nx_xnup_u32(blob + 4) != bytes - 8) return 0;
    while (at < bytes) {
        unsigned i, end = 16;
        uint32_t size;
        size_t padded;
        struct nx_xnup_entry *entry;
        if (bytes - at < 24) return 0;
        if (!blob[at]) {
            for (i = 0; i < bytes - at; ++i)
                if (blob[at + i]) return 0;
            at = bytes;
            break;
        }
        if (count == NX_XNUP_MAX_ENTRIES) return 0;
        for (i = 0; i < 16; ++i) {
            const unsigned c = blob[at + i];
            if (!c && end == 16) end = i;
            if (end != 16) {
                if (c) return 0;
            } else if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                         (c >= '0' && c <= '9') || c == '.' || c == '_' || c == '-')) return 0;
        }
        if (!end || end == 16 || nx_xnup_u32(blob + at + 20)) return 0;
        entry = &out->entries[count];
        for (i = 0; i < 16; ++i) entry->name[i] = (char)blob[at + i];
        for (i = 0; i < count; ++i)
            if (nx_xnup_name_equal(out->entries[i].name, entry->name)) return 0;
        size = nx_xnup_u32(blob + at + 16);
        at += 24;
        if (size > bytes - at) return 0;
        // Check before rounding, including on a 32-bit host.
        padded = (size_t)size + ((16u - (size & 15u)) & 15u);
        if (padded < size || padded > bytes - at) return 0;
        for (i = size; i < padded; ++i) if (blob[at + i]) return 0;
        entry->data = blob + at;
        entry->size = size;
        ++count;
        at += padded;
    }
    if (!count || at != bytes) return 0;
    out->count = count;
    return 1;
}

static inline const struct nx_xnup_entry *nx_xnup_find(
    const struct nx_xnup_directory *directory, const char *name) {
    unsigned i;
    if (!directory || directory->count > NX_XNUP_MAX_ENTRIES || !name) return 0;
    for (i = 0; i < directory->count; ++i)
        if (nx_xnup_name_equal(directory->entries[i].name, name)) return &directory->entries[i];
    return 0;
}
#endif
