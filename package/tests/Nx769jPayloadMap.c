// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jPayloadMap.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned char *load(const char *path, size_t *bytes) {
    FILE *file = fopen(path, "rb");
    assert(file);
    assert(!fseek(file, 0, SEEK_END));
    long length = ftell(file);
    assert(length > 0 && length < 1048576);
    rewind(file);
    unsigned char *data = malloc((size_t)length);
    assert(data && fread(data, 1, (size_t)length, file) == (size_t)length);
    fclose(file);
    *bytes = (size_t)length;
    return data;
}

int main(int argc, char **argv) {
    assert(argc == 2 || argc == 3);
    size_t bytes = 0;
    unsigned char *tree = load(argv[1], &bytes);
    unsigned char *original = malloc(bytes);
    assert(original);
    memcpy(original, tree, bytes);
    struct nx_adt_view view;
    assert(nx_adt_inspect(tree, bytes, &view) && nx_adt_nx769j(&view));
    assert(view.memory_map_count == 1 && view.driver_pack.bytes == 16);
    struct nx_boot_span owned = {0x100000, 0x10000};
    struct nx_boot_span spans[4] = {
        {0x100000, 0x1000}, {0x101000, 0x1000},
        {0x102000, 0x1000}, {0x103000, 0x1000},
    };
    assert(nx_payload_map(tree, bytes, owned, spans, 4));
    assert(nx_adt_inspect(tree, bytes, &view));
    assert(nx_memory_read64(view.trust_cache.value) == spans[0].base);
    assert(nx_memory_read64(view.packed_ramdisk.value) == spans[1].base);
    assert(nx_memory_read64(view.gpu_addon.value) == spans[2].base);
    assert(nx_memory_read64(view.driver_pack.value) == spans[3].base);

    unsigned char *three = malloc(bytes);
    assert(three);
    memcpy(three, original, bytes);
    assert(nx_payload_map(three, bytes, owned, spans, 3));
    struct nx_adt_view fresh;
    assert(nx_adt_inspect(three, bytes, &fresh));
    assert(nx_memory_read64(fresh.driver_pack.value) == 0);

    unsigned char *missing = malloc(bytes);
    assert(missing);
    memcpy(missing, original, bytes);
    unsigned char *key = NULL;
    for (size_t i = 0; i + 10 <= bytes; ++i)
        if (!memcmp(missing + i, "DriverPack", 10)) { key = missing + i; break; }
    assert(key);
    memcpy(key, "DriverXack", 10);
    assert(!nx_payload_map(missing, bytes, owned, spans, 4));

    unsigned char *before = malloc(bytes);
    assert(before);
    memcpy(before, original, bytes);
    struct nx_boot_span overlap[4] = {spans[0], spans[1], spans[2], spans[0]};
    assert(!nx_payload_map(original, bytes, owned, overlap, 4));
    assert(!memcmp(before, original, bytes));
    struct nx_boot_span outside[4] = {spans[0], spans[1], spans[2], {0x200000, 0x1000}};
    assert(!nx_payload_map(original, bytes, owned, outside, 4));
    assert(!memcmp(before, original, bytes));
    if (argc == 3) {
        size_t fwBytes = 0;
        unsigned char *fw = load(argv[2], &fwBytes);
        unsigned char *unchanged = malloc(fwBytes);
        assert(unchanged);
        memcpy(unchanged, fw, fwBytes);
        struct nx_boot_span fwSpans[5] = {spans[0], spans[1], spans[2], spans[3], {0x104000, 0x6000}};
        assert(!nx_payload_map_full(original, bytes, owned, fwSpans, 4, 1));
        assert(!nx_payload_map(fw, fwBytes, owned, spans, 4));
        fwSpans[4].base = 0x103000;
        assert(!nx_payload_map_full(fw, fwBytes, owned, fwSpans, 4, 1));
        fwSpans[4].base = 0x104001;
        assert(!nx_payload_map_full(fw, fwBytes, owned, fwSpans, 4, 1));
        fwSpans[4].base = 0x104000;
        fwSpans[4].bytes = 20480;
        assert(!nx_payload_map_full(fw, fwBytes, owned, fwSpans, 4, 1));
        fwSpans[4].bytes = 0x6000;
        assert(!memcmp(fw, unchanged, fwBytes));
        assert(nx_payload_map_full(fw, fwBytes, owned, fwSpans, 4, 1));
        assert(nx_adt_inspect(fw, fwBytes, &view));
        assert(nx_memory_read64(view.adsp.value) == 0x104000);
        assert(nx_memory_read64(view.adsp.value + 8) == 0x6000);
        assert(!nx_payload_map_full(fw, fwBytes, owned, fwSpans, 4, 1));
        // The QEMU entry fixture omits the separate board pack.
        fwSpans[3] = fwSpans[4];
        assert(nx_payload_map_full(unchanged, fwBytes, owned, fwSpans, 3, 1));
        assert(nx_adt_inspect(unchanged, fwBytes, &view));
        assert(nx_memory_read64(view.adsp.value) == 0x104000);
        assert(nx_memory_read64(view.driver_pack.value) == 0);
        free(fw);
        free(unchanged);
    }
    free(before); free(missing); free(three); free(original); free(tree);
    puts("DriverPack memory-map mapping passed");
    return 0;
}
