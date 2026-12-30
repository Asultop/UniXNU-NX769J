// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jAdt.h"
#include <stdio.h>
#include <stdlib.h>
int main(int argc, char **argv) {
    struct nx_adt_view view;
    unsigned char *data;
    FILE *file;
    long bytes;
    if ((argc != 2 && argc != 3) || !(file = fopen(argv[1], "rb"))) return 2;
    if (fseek(file, 0, SEEK_END) || (bytes = ftell(file)) < 0 || bytes > 1048576 || fseek(file, 0, SEEK_SET)) return 3;
    data = malloc((size_t)bytes + 1);
    if (!data || fread(data, 1, (size_t)bytes, file) != (size_t)bytes) return 4;
    fclose(file);
    int format = nx_adt_inspect(data, (size_t)bytes, &view);
    int board = format && nx_adt_nx769j(&view);
    printf("format=%d board=%d nodes=%u props=%u cpus=%x\n", format, board, view.nodes, view.properties, view.cpu_mask);
    if (argc == 3) {
        size_t i;
        for (i = 0; i < (size_t)bytes; ++i) {
            if (nx_adt_inspect(data, i, &view)) { free(data); return 5; }
        }
        for (i = 0; i < (size_t)bytes; i += 7) {
            data[i] ^= 128;
            if (nx_adt_inspect(data, (size_t)bytes, &view)) (void)nx_adt_nx769j(&view);
            data[i] ^= 128;
        }
        printf("ADT stress: %ld truncations and %zu mutations completed\n", bytes, ((size_t)bytes + 6) / 7);
    }
    free(data); return 0;
}
