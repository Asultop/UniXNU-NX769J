// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jDriverPack.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv) {
    assert(argc == 2);
    FILE *file = fopen(argv[1], "rb");
    assert(file);
    assert(!fseek(file, 0, SEEK_END));
    long length = ftell(file);
    assert(length > 0 && length < 1048576);
    rewind(file);
    unsigned char *blob = malloc((size_t)length);
    assert(blob && fread(blob, 1, (size_t)length, file) == (size_t)length);
    fclose(file);
    struct nx_driver_bundle_view bundle = {0};
    assert(nx_driver_bundle_view_init(blob, (size_t)length, &bundle));
    assert(bundle.header->module_count >= 1);
    for (unsigned i = 0; i < bundle.header->module_count; ++i) {
        struct nx_driver_image_view image = {0};
        assert(nx_driver_image_view_init(bundle.data + bundle.entries[i].image_offset,
                                         bundle.entries[i].image_bytes, &image));
        assert(image.header->text_bytes && image.header->data_bytes);
    }
    assert(!nx_driver_bundle_view_init(blob, (size_t)length - 1, &bundle));
    assert(nx_driver_bundle_view_init(blob, (size_t)length, &bundle));
    if (bundle.header->module_count > 1) {
        struct nx_driver_bundle_entry *entries =
            (struct nx_driver_bundle_entry *)(blob + sizeof(struct nx_driver_bundle_header));
        memcpy(entries[1].name, entries[0].name, sizeof(entries[0].name));
        assert(!nx_driver_bundle_view_init(blob, (size_t)length, &bundle));
    }
    free(blob);
    puts("driver bundle ABI passed");
    return 0;
}