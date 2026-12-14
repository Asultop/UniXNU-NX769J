// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cassert>
#include <initializer_list>
#include <cstdio>
#include <cstring>
#include <cstdint>
#define NX769J_RAM_DATA 1
#include "../storage/Nx769jUfsReadOnly.h"
#include "../storage/Nx769jModemReader.h"

using namespace nx_modem;
static FILE *table, *image;
static bool transfer(Request request, void *destination) {
    const uint32_t bytes = request.blocks * 4096;
    uint8_t packet[32] = {1, uint8_t(bytes ? 0x40 : 0), 4};
    if (bytes) {
        for (int i = 0; i < 4; ++i) {
            packet[12+i] = uint8_t(bytes >> (24 - i * 8));
            packet[18+i] = uint8_t(request.lba >> (24 - i * 8));
        }
        packet[16] = 0x28;
        packet[24] = uint8_t(request.blocks);
    }
    const unsigned direction = bytes ? 2 : 0;
    assert(!nxUfsPermitted(packet, direction, bytes));
    nxFirmwareRequest = request;
    const bool allowed = nxUfsPermitted(packet, direction, bytes);
    assert(!nxUfsPermitted(packet, 1, bytes));
    for (unsigned i = 0; i < sizeof(packet); ++i) {
        packet[i] ^= 1;
        assert(!nxUfsPermitted(packet, direction, bytes));
        packet[i] ^= 1;
    }
    nxFirmwareRequest = {};
    if (!allowed || !destination || !bytes) return allowed;
    FILE *source = request.phase == 1 ? table : image;
    const auto base = request.phase == 1 ? 0 : First;
    return source && !fseek(source, long((request.lba - base) * 4096), SEEK_SET) &&
           fread(destination, 1, bytes, source) == bytes;
}

// In replay mode Python supplies SHA-256 for exactly the bytes this reader
// returns. No specific file locations or hashes are assumed by the harness.
static bool hash(const uint8_t *data, size_t bytes, uint8_t *digest) {
    char response[65] = {};
    for (size_t i = 0; i < bytes; ++i) printf("%02x", unsigned(data[i]));
    printf("\n");
    fflush(stdout);
    if (scanf("%64s", response) != 1 || strlen(response) != 64) return false;
    for (unsigned i = 0; i < 32; ++i) {
        unsigned value;
        if (sscanf(response + i * 2, "%02x", &value) != 1) return false;
        digest[i] = uint8_t(value);
    }
    return true;
}
int main(int argc, char **argv) {
    assert(transfer({1, 0, 0}, nullptr) && transfer({1, 1, 1}, nullptr) && transfer({1, 2, 3}, nullptr));
    assert(!transfer({1, 0, 1}, nullptr) && !transfer({1, 2, 4}, nullptr));
    assert(transfer({2, First, 1}, nullptr) && transfer({2, First+Blocks-1, 1}, nullptr));
    for (uint32_t lba : {0u, 1u, First-1, First+Blocks, 112006u, 0xffffffffu})
        assert(!transfer({2, lba, 1}, nullptr));
    assert(!transfer({2, First, 2}, nullptr));
    if (argc == 1) return 0;
    assert(argc == 3);
    table = fopen(argv[1], "rb");
    image = fopen(argv[2], "rb");
    assert(table && image);
    static Reader r;
    const bool ok = r.inspect(transfer, hash);
    printf("result %u %u %u %u %u %u %u %u %u %u\n", unsigned(ok), r.step, r.matched, r.reads, r.calls,
           r.planStatus, r.segments, r.loaded, r.zero, r.config);
    fclose(table);
    fclose(image);
    return 0;
}
