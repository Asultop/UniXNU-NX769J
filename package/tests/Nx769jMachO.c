// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jMachO.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static void u32(uint8_t *p, uint32_t v) {
    unsigned i; for (i = 0; i < 4; ++i) p[i] = (uint8_t)(v >> (8 * i));
}
static void u64(uint8_t *p, uint64_t v) {
    u32(p, (uint32_t)v); u32(p + 4, (uint32_t)(v >> 32));
}
static void fixture(uint8_t *file) {
    memset(file, 0, 1024);
    u32(file, 0xfeedfacf); u32(file + 4, 0x100000c); u32(file + 8, 0x80000002);
    u32(file + 12, 2); u32(file + 16, 3); u32(file + 20, 432);
    u32(file + 32, 0x19); u32(file + 36, 72);
    u64(file + 56, 0xfffffff007004000ULL); u64(file + 64, 4096);
    u64(file + 72, 0); u64(file + 80, 528); u32(file + 88, 5); u32(file + 92, 5);
    u32(file + 104, 0x19); u32(file + 108, 72);
    u64(file + 128, 0xfffffff007005000ULL); u64(file + 136, 128);
    u64(file + 144, 544); u64(file + 152, 4); u32(file + 160, 3); u32(file + 164, 3);
    u32(file + 176, 5); u32(file + 180, 288); u32(file + 184, 6); u32(file + 188, 68);
    u64(file + 448, 0xfffffff007004200ULL);
    file[544] = 1; file[545] = 2; file[546] = 3; file[547] = 4;
}
static void unchanged(const uint8_t *target) {
    unsigned i; for (i = 0; i < 8192; ++i) assert(target[i] == 0xa5);
}
static int audit_file(const char *path) {
    FILE *input = fopen(path, "rb");
    struct nx_macho_image image;
    uint8_t *source, *target;
    long length;
    size_t span;
    unsigned i;
    if (!input || fseek(input, 0, SEEK_END)) return 2;
    length = ftell(input);
    if (length <= 0 || length > 256 * 1024 * 1024 || fseek(input, 0, SEEK_SET)) return 3;
    source = (uint8_t *)malloc((size_t)length);
    if (!source || fread(source, 1, (size_t)length, input) != (size_t)length) return 4;
    fclose(input);
    enum nx_macho_status status = nx_macho_inspect(source, (size_t)length, &image);
    if (status != NX_MACHO_OK) {
        printf("native audit rejected status=%u\n", (unsigned)status);
        free(source); return 5;
    }
    if (image.high - image.low > 512u * 1024 * 1024) return 6;
    span = (size_t)(image.high - image.low);
    target = (uint8_t *)malloc(span);
    if (!target) return 7;
    memset(target, 0xa5, span);
    if (nx_macho_stage(source, (size_t)length, target, span, &image) != NX_MACHO_OK) return 8;
    for (i = 0; i < image.count; ++i) {
        const struct nx_macho_segment *segment = &image.segments[i];
        size_t offset = (size_t)(segment->address - image.low), j;
        if (memcmp(target + offset, source + segment->fileoff, (size_t)segment->filebytes)) return 9;
        for (j = (size_t)segment->filebytes; j < segment->size; ++j)
            if (target[offset + j]) return 10;
    }
    printf("native staging verified segments=%u span=%zu entry=%llx fixups_bytes=%u runtime_qualified=0\n",
           image.count, span, (unsigned long long)image.entry, image.fixups_bytes);
    free(target); free(source); return 0;
}
int main(int argc, char **argv) {
    if (argc == 2) return audit_file(argv[1]);
    uint8_t file[1024], bad[1024], target[8192];
    struct nx_macho_image image;
    unsigned i;
    fixture(file); memset(target, 0xa5, sizeof(target));
    u32(file + 8, 0xc0000002);
    assert(nx_macho_stage(file, sizeof(file), target, sizeof(target), &image) == NX_MACHO_OK);
    assert(image.count == 2 && image.entry - image.low == 512);
    assert(!memcmp(target, file, 528) && !memcmp(target + 4096, file + 544, 4));
    for (i = 528; i < 4096; ++i) assert(!target[i]);
    for (i = 4100; i < 4224; ++i) assert(!target[i]);
    assert(target[4224] == 0xa5 && target[8191] == 0xa5);
    memcpy(bad, file, sizeof(file)); u64(bad + 128, 0xfffffff007005800ULL);
    memset(target, 0xa5, sizeof(target));
    assert(nx_macho_stage(bad, sizeof(bad), target, sizeof(target), &image) == NX_MACHO_OK);
    for (i = 4096; i < 6144; ++i) assert(target[i] == 0xa5);
    assert(!memcmp(target + 6144, file + 544, 4));
    const unsigned offsets[] = {0, 4, 8, 12, 16, 20, 36, 108, 180, 184, 188};
    for (i = 0; i < sizeof(offsets)/sizeof(offsets[0]); ++i) {
        memcpy(bad, file, sizeof(file)); u32(bad + offsets[i], 0xffffffff);
        memset(target, 0xa5, sizeof(target));
        assert(nx_macho_stage(bad, sizeof(bad), target, sizeof(target), &image) != NX_MACHO_OK);
        assert(image.count == 0); unchanged(target);
    }
    for (i = 0; i < 464; ++i) {
        memset(target, 0xa5, sizeof(target));
        assert(nx_macho_stage(file, i, target, sizeof(target), &image) != NX_MACHO_OK);
        unchanged(target);
    }
    memcpy(bad, file, sizeof(file)); u64(bad + 128, 0xfffffff007004000ULL);
    assert(nx_macho_stage(bad, sizeof(bad), target, sizeof(target), &image) == NX_MACHO_OVERLAP);
    unchanged(target);
    memcpy(bad, file, sizeof(file)); u64(bad + 144, 1023);
    assert(nx_macho_stage(bad, sizeof(bad), target, sizeof(target), &image) == NX_MACHO_SEGMENT);
    unchanged(target);
    memcpy(bad, file, sizeof(file)); u64(bad + 448, 0xfffffff007005000ULL);
    assert(nx_macho_stage(bad, sizeof(bad), target, sizeof(target), &image) == NX_MACHO_ENTRY);
    unchanged(target);
    assert(nx_macho_stage(file, sizeof(file), target, 100, &image) == NX_MACHO_CAPACITY);
    unchanged(target);
    memcpy(target, file, sizeof(file));
    assert(nx_macho_stage(target, sizeof(file), target, sizeof(target), &image) == NX_MACHO_ALIAS);
    assert(!memcmp(target, file, sizeof(file)));
    fixture(bad);
    memmove(bad + 184, bad + 104, 360);
    u32(bad + 20, 512); u32(bad + 36, 152); u32(bad + 96, 1);
    u64(bad + 80, 640); u64(bad + 224, 800);
    u64(bad + 528, 0xfffffff007004260ULL);
    memset(bad + 104, 0, 80);
    memcpy(bad + 104, "__thread_starts", 15);
    memcpy(bad + 120, "__TEXT", 6);
    u64(bad + 136, 0xfffffff007004258ULL); u64(bad + 144, 8); u32(bad + 152, 600);
    assert(nx_macho_inspect(bad, sizeof(bad), &image) == NX_MACHO_OK);
    assert(image.threaded_offset == 600 && image.threaded_bytes == 8);
    u32(bad + 152, UINT32_MAX);
    memset(target, 0xa5, sizeof(target));
    assert(nx_macho_stage(bad, sizeof(bad), target, sizeof(target), &image) == NX_MACHO_SEGMENT);
    unchanged(target);
    puts("NX769J native Mach-O staging, BSS, bounds and no-partial-write checks passed");
    return 0;
}
