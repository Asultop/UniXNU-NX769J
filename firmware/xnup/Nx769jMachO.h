// SPDX-License-Identifier: BSD-2-Clause-Patent
// Native arm64e segment staging. Relocation and PAC are separate loader steps.
#ifndef NX769J_MACHO_H
#define NX769J_MACHO_H
#include "Nx769jXnup.h"
#ifdef NX_LOADER_FAST_RESIDENT
#include "Nx769jLoaderMemory.h"
#endif

#define NX_MACHO_SEGMENTS 64u
enum nx_macho_status {
    NX_MACHO_OK = 0, NX_MACHO_HEADER, NX_MACHO_COMMAND, NX_MACHO_SEGMENT,
    NX_MACHO_OVERLAP, NX_MACHO_ENTRY, NX_MACHO_CAPACITY, NX_MACHO_ALIAS
};
struct nx_macho_segment {
    uint64_t address, size, fileoff, filebytes;
    uint32_t protection;
};
struct nx_macho_image {
    uint64_t low, high, entry;
    uint32_t count, fixups_offset, fixups_bytes;
    uint32_t threaded_offset, threaded_bytes;
    struct nx_macho_segment segments[NX_MACHO_SEGMENTS];
};
static inline uint64_t nx_macho_u64(const uint8_t *p) {
    return nx_xnup_u32(p) | (uint64_t)nx_xnup_u32(p + 4) << 32;
}

// Source bytes remain stable throughout validation and staging.
static inline enum nx_macho_status nx_macho_inspect(
    const uint8_t *file, size_t bytes, struct nx_macho_image *out) {
    size_t at = 32, end;
    uint32_t commands, i;
    unsigned have_entry = 0, have_fixups = 0, executable = 0;
    if (!out) return NX_MACHO_HEADER;
    out->count = 0;
    out->fixups_offset = out->fixups_bytes = 0;
    out->threaded_offset = out->threaded_bytes = 0;
    out->low = UINT64_MAX; out->high = out->entry = 0;
    if (!file || bytes < 32 || nx_xnup_u32(file) != 0xfeedfacfu ||
        nx_xnup_u32(file + 4) != 0x100000cu ||
        (nx_xnup_u32(file + 8) != 0x80000002u && nx_xnup_u32(file + 8) != 0xc0000002u) ||
        nx_xnup_u32(file + 12) != 2)
        return NX_MACHO_HEADER;
    commands = nx_xnup_u32(file + 16);
    end = nx_xnup_u32(file + 20);
    if (end > bytes - 32 || commands > end / 8) return NX_MACHO_COMMAND;
    end += 32;
    for (i = 0; i < commands; ++i) {
        uint32_t command, length;
        if (end - at < 8) return NX_MACHO_COMMAND;
        command = nx_xnup_u32(file + at);
        length = nx_xnup_u32(file + at + 4);
        if (length < 8 || (length & 7) || length > end - at || command == 0x80000035u)
            return NX_MACHO_COMMAND;
        if (command == 0x19) {
            struct nx_macho_segment segment;
            uint32_t j, maximum, sections;
            if (length < 72) return NX_MACHO_SEGMENT;
            segment.address = nx_macho_u64(file + at + 24);
            segment.size = nx_macho_u64(file + at + 32);
            segment.fileoff = nx_macho_u64(file + at + 40);
            segment.filebytes = nx_macho_u64(file + at + 48);
            maximum = nx_xnup_u32(file + at + 56);
            segment.protection = nx_xnup_u32(file + at + 60);
            sections = nx_xnup_u32(file + at + 64);
            if (sections > (length - 72) / 80 ||
                segment.filebytes > segment.size || segment.fileoff > bytes ||
                segment.filebytes > bytes - segment.fileoff ||
                segment.size > UINT64_MAX - segment.address ||
                (segment.protection & ~maximum)) return NX_MACHO_SEGMENT;
            for (j = 0; j < sections; ++j) {
                static const char wanted[16] = "__thread_starts";
                const uint8_t *section = file + at + 72 + 80 * j;
                unsigned k, matches = 1;
                for (k = 0; k < 16; ++k) if (section[k] != (uint8_t)wanted[k]) matches = 0;
                if (matches) {
                    const uint64_t address = nx_macho_u64(section + 32);
                    const uint64_t section_bytes = nx_macho_u64(section + 40);
                    const uint32_t offset = nx_xnup_u32(section + 48);
                    if (section_bytes) {
                        if (out->threaded_bytes || section_bytes > UINT32_MAX || section_bytes < 4 ||
                            (section_bytes & 3) || offset > bytes || section_bytes > bytes - offset ||
                            address < segment.address || address - segment.address > segment.filebytes ||
                            section_bytes > segment.filebytes - (address - segment.address) ||
                            offset != segment.fileoff + address - segment.address)
                            return NX_MACHO_SEGMENT;
                        out->threaded_offset = offset;
                        out->threaded_bytes = (uint32_t)section_bytes;
                    }
                }
            }
            if (segment.size) {
                if (out->count == NX_MACHO_SEGMENTS) return NX_MACHO_SEGMENT;
                for (j = 0; j < out->count; ++j) {
                    const struct nx_macho_segment *prior = &out->segments[j];
                    if (segment.address < prior->address + prior->size &&
                        prior->address < segment.address + segment.size) return NX_MACHO_OVERLAP;
                }
                out->segments[out->count++] = segment;
                if (segment.address < out->low) out->low = segment.address;
                if (segment.address + segment.size > out->high) out->high = segment.address + segment.size;
            }
        } else if (command == 5) {
            if (have_entry || length < 288 || nx_xnup_u32(file + at + 8) != 6 ||
                nx_xnup_u32(file + at + 12) != 68) return NX_MACHO_ENTRY;
            out->entry = nx_macho_u64(file + at + 272);
            have_entry = 1;
        } else if (command == 0x80000034u) {
            if (have_fixups || length != 16) return NX_MACHO_COMMAND;
            out->fixups_offset = nx_xnup_u32(file + at + 8);
            out->fixups_bytes = nx_xnup_u32(file + at + 12);
            if (out->fixups_offset > bytes || out->fixups_bytes > bytes - out->fixups_offset)
                return NX_MACHO_COMMAND;
            have_fixups = 1;
        }
        at += length;
    }
    if (at != end || !out->count || !have_entry || (out->entry & 3)) return NX_MACHO_ENTRY;
    for (i = 0; i < out->count; ++i) {
        const struct nx_macho_segment *segment = &out->segments[i];
        if ((segment->protection & 4) && out->entry >= segment->address &&
            out->entry - segment->address < segment->filebytes) executable = 1;
    }
    return executable ? NX_MACHO_OK : NX_MACHO_ENTRY;
}

// Caller owns the destination allocation. Validate the entire image before
// the first store. Preserve gaps and bytes outside segment extents.
// Success stages bytes only. It does not confer relocation/PAC readiness.
static inline enum nx_macho_status nx_macho_stage(
    const uint8_t *file, size_t bytes, uint8_t *destination, size_t capacity,
    struct nx_macho_image *out) {
    struct nx_macho_image image;
    enum nx_macho_status status;
    uint32_t i;
    uintptr_t source_at = (uintptr_t)file, destination_at = (uintptr_t)destination;
    if (!out) return NX_MACHO_HEADER;
    out->count = 0;
    status = nx_macho_inspect(file, bytes, &image);
    if (status != NX_MACHO_OK) return status;
    if (!destination || image.high - image.low > capacity) return NX_MACHO_CAPACITY;
    if (bytes > UINTPTR_MAX - source_at || capacity > UINTPTR_MAX - destination_at ||
        (source_at < destination_at + capacity && destination_at < source_at + bytes))
        return NX_MACHO_ALIAS;
    for (i = 0; i < image.count; ++i) {
        const struct nx_macho_segment *segment = &image.segments[i];
        size_t offset = (size_t)(segment->address - image.low);
#ifdef NX_LOADER_FAST_RESIDENT
        nx_loader_copy(destination + offset, file + segment->fileoff, segment->filebytes);
        nx_loader_fill(destination + offset + segment->filebytes, 0, segment->size - segment->filebytes);
#else
        size_t j;
        for (j = 0; j < segment->filebytes; ++j)
            destination[offset + j] = file[segment->fileoff + j];
        for (; j < segment->size; ++j) destination[offset + j] = 0;
#endif
    }
    *out = image;
    return NX_MACHO_OK;
}
#endif
