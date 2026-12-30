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
    struct nx_driver_manifest_view view;
    assert(nx_driver_manifest_view_init(blob, (size_t)length, &view));
    assert(view.header->module_count >= 1 && view.header->implemented_count <= view.header->module_count);
    printf("driver manifest: modules=%u implemented=%u first=%s\n",
           view.header->module_count, view.header->implemented_count, view.modules[0].name);
    blob[sizeof(struct nx_driver_manifest_header)] = 1;
    blob[sizeof(struct nx_driver_manifest_header) + 1] = 0;
    assert(!nx_driver_manifest_view_init(blob, (size_t)length, &view));
    free(blob);
    puts("driver manifest ABI passed");
    return 0;
}
