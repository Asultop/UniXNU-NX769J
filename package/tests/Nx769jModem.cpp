// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cassert>
#include <vector>
#include <initializer_list>
#include <cstdio>
#include <cstring>
#include <cstdint>
#define NX769J_RAM_DATA 1
#include "../storage/Nx769jUfsReadOnly.h"
#include "../storage/Nx769jAdspSplit.h"
#include "../battery/adsp/tests/PasReplay.h"

using namespace nx_modem;
static FILE *table, *image;
static bool failData;
static uint32_t failAfter;
static uint32_t dataCommands;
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
    if (request.phase == 3 && ++dataCommands == failAfter && failData) return false;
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
// Send the byte stream to hashlib in bounded hex records. Never use the
// metadata table as the digest provider in this cross-check.
struct Sha384 {
    void start() { puts("begin"); }
    void update(const uint8_t *data, size_t bytes) {
        static char line[RunBytes * 2 + 1];
        const char digits[] = "0123456789abcdef";
        assert(bytes <= RunBytes);
        for (size_t i = 0; i < bytes; ++i) {
            line[i * 2] = digits[data[i] >> 4];
            line[i * 2 + 1] = digits[data[i] & 15];
        }
        line[bytes * 2] = 0;
        puts(line);
    }
    bool finish(uint8_t *digest) {
        puts("end");
        fflush(stdout);
        char response[97] = {};
        if (scanf("%96s", response) != 1 || strlen(response) != 96) return false;
        for (unsigned i = 0; i < 48; ++i) {
            unsigned value;
            if (sscanf(response + i * 2, "%02x", &value) != 1) return false;
            digest[i] = uint8_t(value);
        }
        return true;
    }
};

int main(int argc, char **argv) {
    assert(transfer({1, 0, 0}, nullptr) && transfer({1, 1, 1}, nullptr) && transfer({1, 2, 3}, nullptr));
    assert(!transfer({1, 0, 1}, nullptr) && !transfer({1, 2, 4}, nullptr));
    assert(transfer({2, First, 1}, nullptr) && transfer({2, First+Blocks-1, 1}, nullptr));
    for (uint32_t lba : {0u, 1u, First-1, First+Blocks, 112006u, 0xffffffffu})
        assert(!transfer({2, lba, 1}, nullptr));
    assert(!transfer({2, First, 2}, nullptr));
    assert(transfer({3, First, RunBlocks}, nullptr));
    assert(transfer({3, First + Blocks - RunBlocks, RunBlocks}, nullptr));
    for (Request rq : {Request{3, First, 0}, {3, First, RunBlocks + 1}, {3, First - 1, 1},
                       {3, First + Blocks - 1, 2}, {3, 0xffffffff, 2}, {4, First, 1}})
        assert(!transfer(rq, nullptr));
    static Reader r;
    static uint8_t buffer[RunBytes];
    SplitAudit audit = {};
    Sha384 sha;
    assert(audit.run(r, buffer, sizeof(buffer), sha) == SplitAudit::NotReady);
    r.streaming = true;
    r.reads = 7167;
    assert(Reader::read(&r, 0, buffer, 8192));
    r.calls = 8192;
    assert(Reader::read(&r, 0, buffer, 10));
    if (argc == 1) return 0;
    assert(argc == 3 || argc == 4);
    table = fopen(argv[1], "rb");
    image = fopen(argv[2], "rb");
    assert(table && image);
    const bool ok = r.inspect(transfer, hash);
    if (argc == 4) {
        assert(ok);
        failData = !strcmp(argv[3], "fault");
        failAfter = 10;
        if (!strcmp(argv[3], "mixed")) r.dtbFile[0] ^= 1;
        if (!strcmp(argv[3], "corrupt")) r.file[NxAdspHeaderBytes + 288 + 48] ^= 1;
        if (!strcmp(argv[3], "tail")) r.file[sizeof(r.file) - 1] ^= 1;
        if (!strcmp(argv[3], "bss")) r.file[NxAdspHeaderBytes + 288 + 48 * 25] ^= 1;
        assert(audit.run(r, buffer, RunBytes - 1, sha) == SplitAudit::NotReady);
        const bool stageMode = strcmp(argv[3], "audit") != 0;
        std::vector<uint8_t> bytes(stageMode ? AdspStage::Capacity + 2 : 0, 0xa5);
        AdspStage stage = {};
        if (stageMode) {
            stage = {bytes.data() + 1, AdspStage::Capacity - 1, 0, 0, 0, true};
            assert(audit.run(r, buffer, RunBytes, sha, &stage) == SplitAudit::Placement);
            assert(!stage.ready && !r.streaming && r.step == 6);
            ++stage.capacity;
        }
        auto status = audit.run(r, buffer, RunBytes, sha, stageMode ? &stage : nullptr);
        assert(stage.ready == (stageMode && status == SplitAudit::Ok));
        if (stageMode) assert(bytes.front() == 0xa5 && bytes.back() == 0xa5);
        if (stage.ready) {
            assert(stage.loads == 56 && stage.copied == r.loaded + r.config && stage.zeroed == r.zero);
            // Test the resulting memory independently of the per-file hashing.
            size_t end = r.config;
            for (unsigned i = 1; i <= r.plan.last_load_program; ++i) {
                const auto &item = r.plan.items[i];
                const size_t start = item.address - NX_ADSP_DTB_BASE;
                for (; end < start; ++end) assert(stage.memory[end] == 0xa5);
                end = start + item.memory_size;
                for (size_t at = start + item.file_size; at < end; ++at) assert(stage.memory[at] == 0);
            }
            assert(end == stage.capacity);
            nx769j_power::replayBoot({{r.dtbFile, 0x8c1000000ULL, 4096}, {r.file, 0x8c2000000ULL, 12288},
                                      stage.memory, stage.capacity, r.matched}, stage.copied + stage.zeroed);
            assert(!stage.segment(true, r.plan.items[1]));
            SplitAudit repeated = {};
            assert(repeated.run(r, buffer, RunBytes, sha, &stage) == SplitAudit::NotReady && !stage.ready);
        }
        assert(!r.streaming && !r.cached && r.step == 7);
        printf("result %u %u %u %u %u %u %u %u %u\n", unsigned(status), audit.image, audit.program,
               audit.files, audit.hashed, audit.bytes, r.reads, r.calls, dataCommands);
    } else printf("result %u %u %u %u %u %u %u %u %u %u\n", unsigned(ok), r.step, r.matched, r.reads, r.calls,
           r.planStatus, r.segments, r.loaded, r.zero, r.config);
    fclose(table);
    fclose(image);
    return 0;
}
