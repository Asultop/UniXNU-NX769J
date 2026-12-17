/* SPDX-License-Identifier: GPL-2.0-only */
/* Host replay only. Exercise the pinned implementation on private copies. */
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "btqca.c"
#include "../BluetoothFirmware.h"

int main(int argc, char **argv) {
    assert(argc > 1 && (argc - 1) % 2 == 0);
    size_t count = (size_t)(argc - 1) / 2;
    struct NxBtFirmware *files = calloc(count, sizeof(*files));
    assert(files);
    struct NxBtCatalog catalog = {files, count};
    struct qbt_platform platform = {.context = &catalog, .firmware_get = nx_bt_firmware_get,
                                    .firmware_put = nx_bt_firmware_put};
    for (size_t n = 0; n < count; ++n) {
        FILE *in = fopen(argv[2*n+2], "rb");
        assert(in && !fseek(in, 0, SEEK_END));
        long size = ftell(in);
        assert(size > 4 && size < 512 * 1024);
        rewind(in);
        uint8_t *raw = malloc((size_t)size);
        assert(raw && fread(raw, 1, (size_t)size, in) == (size_t)size);
        fclose(in);
        files[n] = (struct NxBtFirmware){argv[2*n+1], raw, (size_t)size};
    }
    const uint8_t *borrowed = files[0].data;
    size_t length = files[0].size;
    assert(platform.firmware_get(NULL, files[0].request, &borrowed, &length) == -EAGAIN);
    assert(!borrowed && !length);
    struct NxBtFirmware pair[] = {files[0], files[0]};
    struct NxBtCatalog duplicate = {pair, 2};
    assert(platform.firmware_get(&duplicate, pair[0].request, &borrowed, &length) == -EINVAL);
    assert(!borrowed && !length);
    const char *missing[] = {"qca/../hmtnv20.bin", "qca/hmtnv20.b0204", "qca/hmtnv21.bin",
                             "qca/hmtnv20.b125", "qca/hmtnv20.b12345", "qca/hmtbtfw20.tlf",
                             "qca/hmtbtfw2g.tlv", "hmtnv20.bin"};
    for (size_t n = 0; n < sizeof(missing) / sizeof(*missing); ++n) {
        assert(platform.firmware_get(&catalog, missing[n], &borrowed, &length) == -ENOENT);
        assert(!borrowed && !length);
    }
    char alternate[64] = "qca/hmtnv20.bfffe";
    assert(platform.firmware_get(&catalog, alternate, &borrowed, &length) == -ENOENT);
    assert(qca_get_alt_nvm_file(alternate, sizeof(alternate)) && !strcmp(alternate, "qca/hmtnv20.bin"));
    const struct NxBtFirmware *plain = NULL;
    for (size_t n = 0; n < count; ++n)
        if (!strcmp(files[n].request, "qca/hmtnv20.bin")) plain = &files[n];
    assert(plain && !platform.firmware_get(&catalog, alternate, &borrowed, &length));
    assert(borrowed == plain->data && length == plain->size);
    platform.firmware_put(&catalog, borrowed, length);
    for (int i = 1; i < argc; i += 2) {
        const char *request = argv[i], *file = argv[i + 1];
        const char *name = strrchr(file, '/');
        assert(name);
        ++name;
        struct qca_fw_config cfg = {.user_baud_rate = QCA_BAUDRATE_3200000};
        if (!strncmp(name, "hmtnv", 5)) {
            unsigned rom = 0, bid = 0;
            int fields = sscanf(name, "hmtnv%2x.b%4x", &rom, &bid);
            assert(fields == 2 || (fields == 1 && !strcmp(name + 7, ".bin")));
            qca_get_nvm_name_by_board(cfg.fwname, sizeof(cfg.fwname), "hmtnv", QCA_WCN7850,
                                      (struct qca_btsoc_version){0}, rom, bid);
            assert(!strcmp(request, cfg.fwname));
            cfg.type = TLV_TYPE_NVM;
        } else {
            assert(!strncmp(request, "qca/hmtbtfw", 11) && !strcmp(request + 4, name));
            cfg.type = TLV_TYPE_PATCH;
        }
        assert(!platform.firmware_get(platform.context, request, &borrowed, &length));
        assert(borrowed == files[i/2].data && length == files[i/2].size);
        size_t size = length;
        uint8_t *copy = malloc(size);
        assert(copy);
        memcpy(copy, borrowed, size);
        platform.firmware_put(platform.context, borrowed, length);
        assert(!qca_tlv_check_data(NULL, &cfg, copy, (size_t)size, QCA_WCN7850));
        if (cfg.type == TLV_TYPE_NVM) {
            unsigned seen = 0;
            for (size_t pos = 4; pos < size;) {
                assert(pos + 12 <= size);
                const uint8_t *p = copy + pos;
                unsigned id = p[0] | p[1] << 8, bytes = p[2] | p[3] << 8;
                pos += 12 + bytes;
                assert(pos <= size);
                if (id == 17) {
                    assert(bytes >= 3 && (p[12] & 128) && p[13] == cfg.user_baud_rate);
                    seen |= 1;
                }
                if (id == 27) {
                    assert(bytes && (p[12] & 1));
                    seen |= 2;
                }
            }
            assert(seen == 3);
        }
        free(copy);
    }
    for (size_t i = 0; i < count; ++i) free((void *)files[i].data);
    free(files);
    printf("Validated %d firmware requests\n", (argc - 1) / 2);
}
