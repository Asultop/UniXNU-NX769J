// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX789J-style vendor_boot driver-pack envelope carried as an XNUP member.
#ifndef NX769J_DRIVER_PACK_H
#define NX769J_DRIVER_PACK_H
#include <stddef.h>
#include <stdint.h>

#define NX_DRIVER_PACK_MAGIC 0x4b505844u /* "DXPK" little endian */
#define NX_DRIVER_PACK_VERSION 1u
#define NX_DRIVER_PACK_ABI 1u
#define NX_DRIVER_PACK_MAX_MANIFEST (1u << 20)

struct nx_driver_pack_header {
    uint32_t magic;
    uint16_t version;
    uint16_t header_bytes;
    uint32_t abi;
    uint32_t manifest_bytes;
    uint32_t payload_bytes;
    uint32_t payload_crc32;
    uint32_t reserved;
};
struct nx_driver_pack_view {
    const struct nx_driver_pack_header *header;
    const uint8_t *manifest;
    const uint8_t *payload;
    size_t bytes;
};

static inline int nx_driver_pack_view_init(const uint8_t *data, size_t bytes,
                                           struct nx_driver_pack_view *out) {
    const struct nx_driver_pack_header *h;
    size_t total;
    if (!data || !out || bytes < sizeof(*h)) return 0;
    h = (const struct nx_driver_pack_header *)data;
    if (h->magic != NX_DRIVER_PACK_MAGIC || h->version != NX_DRIVER_PACK_VERSION ||
        h->header_bytes != sizeof(*h) || h->abi != NX_DRIVER_PACK_ABI ||
        !h->manifest_bytes || h->manifest_bytes > NX_DRIVER_PACK_MAX_MANIFEST ||
        !h->payload_bytes || h->reserved ||
        (uint64_t)h->manifest_bytes + (uint64_t)h->payload_bytes > (uint64_t)SIZE_MAX) return 0;
    total = sizeof(*h) + (size_t)h->manifest_bytes + (size_t)h->payload_bytes;
    if (total != bytes) return 0;
    out->header = h;
    out->manifest = data + sizeof(*h);
    out->payload = out->manifest + h->manifest_bytes;
    out->bytes = bytes;
    return 1;
}


#define NX_DRIVER_IMAGE_MAGIC 0x49585044u /* "DXPI" little endian */
#define NX_DRIVER_IMAGE_VERSION 2u
struct nx_driver_image_header {
    uint32_t magic;
    uint32_t version;
    uint32_t header_bytes;
    uint32_t flags;
    uint64_t text_va;
    uint64_t data_va;
    uint32_t text_bytes;
    uint32_t data_bytes;
    uint32_t advance_offset;
    uint32_t quiesce_offset;
    uint32_t bss_bytes;
    uint32_t reserved1;
};
struct nx_driver_image_view {
    const struct nx_driver_image_header *header;
    const uint8_t *text;
    const uint8_t *data;
    size_t bytes;
};
static inline int nx_driver_image_view_init(const uint8_t *data, size_t bytes,
                                            struct nx_driver_image_view *out) {
    const struct nx_driver_image_header *h;
    size_t total;
    if (!data || !out || bytes < sizeof(*h)) return 0;
    h = (const struct nx_driver_image_header *)data;
    if (h->magic != NX_DRIVER_IMAGE_MAGIC || h->version != NX_DRIVER_IMAGE_VERSION ||
        h->header_bytes != sizeof(*h) || h->flags || h->reserved1 ||
        !h->text_bytes || h->text_bytes > (1u << 20) || h->data_bytes > (1u << 20) ||
        h->bss_bytes > (1u << 20) || (h->text_va & 15u) || (h->data_va & 15u) ||
        h->advance_offset >= h->text_bytes || h->quiesce_offset >= h->text_bytes ||
        (h->advance_offset & 3u) || (h->quiesce_offset & 3u)) return 0;
    total = sizeof(*h) + (size_t)h->text_bytes + (size_t)h->data_bytes;
    if (total != bytes) return 0;
    out->header = h;
    out->text = data + sizeof(*h);
    out->data = out->text + h->text_bytes;
    out->bytes = bytes;
    return 1;
}

/* A DXPB payload carries every externalized adapter image in one verified
 * buffer. Entries are ordered and non-overlapping; each image is a DXPI. */
#define NX_DRIVER_BUNDLE_MAGIC 0x42505844u /* "DXPB" little endian */
#define NX_DRIVER_BUNDLE_VERSION 1u
#define NX_DRIVER_BUNDLE_MAX_MODULES 16u
struct nx_driver_bundle_header {
    uint32_t magic;
    uint32_t version;
    uint32_t header_bytes;
    uint32_t module_count;
};
struct nx_driver_bundle_entry {
    char name[16];
    uint32_t image_offset;
    uint32_t image_bytes;
};
struct nx_driver_bundle_view {
    const struct nx_driver_bundle_header *header;
    const struct nx_driver_bundle_entry *entries;
    const uint8_t *data;
    size_t bytes;
};
static inline int nx_driver_bundle_view_init(const uint8_t *data, size_t bytes,
                                             struct nx_driver_bundle_view *out) {
    const struct nx_driver_bundle_header *h;
    const struct nx_driver_bundle_entry *entries;
    size_t table, previous_end;
    unsigned i, j;
    if (!data || !out || bytes < sizeof(*h)) return 0;
    h = (const struct nx_driver_bundle_header *)data;
    if (h->magic != NX_DRIVER_BUNDLE_MAGIC || h->version != NX_DRIVER_BUNDLE_VERSION ||
        h->header_bytes != sizeof(*h) || !h->module_count ||
        h->module_count > NX_DRIVER_BUNDLE_MAX_MODULES) return 0;
    table = sizeof(*h) + (size_t)h->module_count * sizeof(struct nx_driver_bundle_entry);
    if (table > bytes) return 0;
    entries = (const struct nx_driver_bundle_entry *)(data + sizeof(*h));
    previous_end = table;
    for (i = 0; i < h->module_count; ++i) {
        const struct nx_driver_bundle_entry *e = &entries[i];
        unsigned length = 0;
        if (!e->name[0] || (e->image_offset & 7u) || e->image_offset < previous_end ||
            e->image_bytes < sizeof(struct nx_driver_image_header) ||
            e->image_offset > bytes || e->image_bytes > bytes - e->image_offset) return 0;
        while (length < sizeof(e->name) && e->name[length]) ++length;
        if (!length || length == sizeof(e->name)) return 0;
        for (j = length; j < sizeof(e->name); ++j) if (e->name[j]) return 0;
        for (j = 0; j < i; ++j) {
            const char *a = e->name, *b = entries[j].name;
            while (*a && *a == *b) { ++a; ++b; }
            if (*a == *b) return 0;
        }
        previous_end = (size_t)e->image_offset + e->image_bytes;
    }
    if (previous_end != bytes) return 0;
    out->header = h;
    out->entries = entries;
    out->data = data;
    out->bytes = bytes;
    return 1;
}

#define NX_DRIVER_MANIFEST_MAGIC 0x4D505844u /* "DXPM" little endian */
#define NX_DRIVER_MANIFEST_VERSION 1u
#define NX_DRIVER_MANIFEST_MAX_MODULES 32u
#define NX_DRIVER_MODULE_IMPLEMENTED 1u
#define NX_DRIVER_MODULE_DEFERRED 2u
#define NX_DRIVER_MODULE_REQUIRED 4u
#define NX_DRIVER_MODULE_PACKED 8u

struct nx_driver_manifest_header {
    uint32_t magic;
    uint16_t version;
    uint16_t header_bytes;
    uint32_t module_count;
    uint32_t implemented_count;
    uint32_t reserved0;
    uint32_t reserved1;
};
struct nx_driver_manifest_module {
    char name[16];
    uint32_t dependency_mask;
    uint32_t stage_mask;
    uint32_t flags;
    uint32_t reserved;
};
struct nx_driver_manifest_view {
    const struct nx_driver_manifest_header *header;
    const struct nx_driver_manifest_module *modules;
    size_t bytes;
};

static inline int nx_driver_manifest_view_init(const uint8_t *data, size_t bytes,
                                               struct nx_driver_manifest_view *out) {
    const struct nx_driver_manifest_header *h;
    size_t total;
    unsigned i, j;
    if (!data || !out || bytes < sizeof(*h)) return 0;
    h = (const struct nx_driver_manifest_header *)data;
    if (h->magic != NX_DRIVER_MANIFEST_MAGIC || h->version != NX_DRIVER_MANIFEST_VERSION ||
        h->header_bytes != sizeof(*h) || !h->module_count ||
        h->module_count > NX_DRIVER_MANIFEST_MAX_MODULES ||
        h->implemented_count > h->module_count || h->reserved0 || h->reserved1) return 0;
    total = sizeof(*h) + (size_t)h->module_count * sizeof(struct nx_driver_manifest_module);
    if (total != bytes) return 0;
    out->header = h;
    out->modules = (const struct nx_driver_manifest_module *)(data + sizeof(*h));
    out->bytes = bytes;
    for (i = 0; i < h->module_count; ++i) {
        const struct nx_driver_manifest_module *m = &out->modules[i];
        unsigned length = 0;
        if (!m->name[0] || m->reserved || (m->flags & ~0xFu) || (m->stage_mask & ~0x7fu)) return 0;
        while (length < sizeof(m->name) && m->name[length]) ++length;
        if (!length || length == sizeof(m->name)) return 0;
        for (j = length; j < sizeof(m->name); ++j) if (m->name[j]) return 0;
        if (m->dependency_mask & ~((1u << i) - 1u)) return 0;
        if (m->stage_mask && (m->stage_mask & 0x41u) != 0x41u) return 0;
        for (j = 0; j < i; ++j) {
            const char *a = m->name, *b = out->modules[j].name;
            while (*a && *a == *b) { ++a; ++b; }
            if (*a == *b) return 0;
        }
    }
    return 1;
}
#endif
