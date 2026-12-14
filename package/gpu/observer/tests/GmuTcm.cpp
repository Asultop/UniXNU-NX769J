// SPDX-License-Identifier: BSD-2-Clause-Patent
// CPU-only NX769J GMU checks against the original local file.
#include "../GmuTcm.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

using namespace nx_gpu::gmu;

namespace {
alignas(4) uint8_t image[FirmwareBytes + 1];
const Firmware fw = {image + 1, FirmwareBytes}; // Byte input may be unaligned.
alignas(4) uint8_t backing[StageBytes];

void reject(Firmware source, const Stage &s, Status expected) {
    TcmStage out;
    memset(&out, 0xa5, sizeof(out));
    assert(stageTcm(source, s, out) == expected);
    for (size_t i = 0; i < sizeof(out); ++i)
        assert(reinterpret_cast<const uint8_t *>(&out)[i] == 0xa5);
}

void invalidInputs() {
    Stage s = {};
    reject({nullptr, FirmwareBytes}, s, Status::BadFirmware);
    reject({image, FirmwareBytes - 1}, s, Status::BadFirmware);
    reject({image, FirmwareBytes + 1}, s, Status::BadFirmware);
    reject(fw, s, Status::BadLayout);
    struct Storage { TcmStage out; uint8_t tail[FirmwareBytes]; } storage = {};
    assert(stageTcm({reinterpret_cast<uint8_t *>(&storage), FirmwareBytes}, s, storage.out) == Status::Alias);
    puts("PASS GMU TCM invalid spans, absent stage, alias and unchanged output");
}

void verify(const Stage &s) {
    TcmStage tcm = {};
    assert(stageTcm(fw, s, tcm) == Status::Ok);
    // Derived separately from the stock file, vendor GMU reg and mainline DTS.
    constexpr struct { unsigned block, file, words, vendor, dts; } expected[] = {
        {11, 0x000c0, 119, 0x5000, 0x3000},
        {13, 0x132ac,  10, 0xcf98, 0xaf98},
        {14, 0x132e4,   6, 0xcfdc, 0xafdc}
    };
    static_assert(TcmTransfers == 3 && TcmBytes == 540, "70900 TCM geometry");
    // Replay into sentinel-filled RAM. Check every byte including both tails
    // and the seven-word gap, even though the first DTCM block is all zero.
    uint8_t actual[0x8000], reference[0x8000];
    memset(actual, 0xa5, sizeof(actual));
    memset(reference, 0xa5, sizeof(reference));
    unsigned used = 0;
    for (unsigned i = 0; i < TcmTransfers; ++i) {
        const TcmTransfer &t = tcm.transfers[i];
        const auto &e = expected[i];
        assert(t.block == e.block && t.wordCount == e.words && t.dataOffset == used);
        const uint64_t address = 0x03d00000 + 4ull * t.kgslWord;
        assert(address == 0x03d68000 + e.vendor && address == 0x03d6a000 + e.dts);
        memcpy(actual + (address - 0x03d6d000), tcm.data + t.dataOffset, 4 * t.wordCount);
        memcpy(reference + (e.vendor - 0x5000), fw.data + e.file, 4 * e.words);
        used += 4 * e.words;
    }
    assert(used == TcmBytes && memcmp(actual, reference, sizeof(actual)) == 0);
    assert(detail::le32(actual) == 0x10007f80 && detail::le32(actual + 4) == 0x105);
    for (unsigned i = 0x7f98; i < 0x7fc0; ++i) assert(actual[i] == 0);
    constexpr uint32_t versions[] = {0x40020014, 0xffffffff, 0x40020010, 0, 0x20060001};
    assert(detail::le32(actual + 0x7fdc) == 0xffffffff);
    for (unsigned i = 0; i < 5; ++i) assert(detail::le32(actual + 0x7fe0 + 4 * i) == versions[i]);
    puts("PASS GMU TCM 119+10+6 words, 32768 replay bytes, both register windows and five version words");
}

void corruptions(const Stage &s) {
    Stage bad = s;
    bad.layout.blocks[13].payloadOffset = UINT32_MAX;
    reject(fw, bad, Status::BadLayout);
    bad = s;
    bad.layout.blocks[14].address = 0x10007ffc;
    reject(fw, bad, Status::BadLayout);
    bad = s;
    bad.layout.blocks[13] = s.layout.blocks[14];
    bad.layout.blocks[14] = s.layout.blocks[13];
    reject(fw, bad, Status::BadLayout);
    // Keep the original Stage and corrupt one byte in each payload in RAM.
    constexpr unsigned offsets[] = {0xc8, 0x132ac, 0x132fb};
    for (unsigned offset : offsets) {
        image[1 + offset] ^= 1;
        reject(fw, s, Status::BadDigest);
        image[1 + offset] ^= 1;
    }
    puts("PASS GMU TCM bad source, destination, order and corruption in each payload");
}
} // namespace

int main(int argc, char **argv) {
    if (argc == 1) {
        invalidInputs();
        return 0;
    }
    assert(argc == 2);
    FILE *file = fopen(argv[1], "rb");
    assert(file && fread(image + 1, 1, FirmwareBytes, file) == FirmwareBytes);
    assert(fgetc(file) == EOF && !ferror(file));
    assert(fclose(file) == 0);
    Stage s = {};
    assert(stage(fw, backing, sizeof(backing), s) == Status::Ok);
    verify(s);
    corruptions(s);
    return 0;
}
