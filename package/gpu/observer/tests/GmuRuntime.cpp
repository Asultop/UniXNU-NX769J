// SPDX-License-Identifier: BSD-2-Clause-Patent
// Replay the NX769J cold handoff with a separate host VA to PA oracle.
#include "../GmuRuntime.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

using namespace nx_gpu::gmu;

namespace {
alignas(PageBytes) PrivateImage image;
uint8_t bytes[FirmwareBytes];
const Firmware fw = {bytes, sizeof(bytes)};
constexpr size_t Count = BackingPages + TablePages;
static_assert(Count == 149, "143 backing and six table pages");

uint64_t physical(const void *p) {
    const uintptr_t delta = reinterpret_cast<uintptr_t>(p) - reinterpret_cast<uintptr_t>(&image);
    const size_t page = delta / PageBytes;
    assert(page < Count && delta % PageBytes == 0);
    return 0x800000000ull + ((page * 71 + 27) % Count) * 0x3000;
}

void expectReject(Firmware input, Status reason) {
    memset(&image.runtime, 0xa5, sizeof(image.runtime));
    assert(bindRuntime(input, image, physical) == reason);
    for (size_t i = 0; i < sizeof(image.runtime); ++i)
        assert(reinterpret_cast<const uint8_t *>(&image.runtime)[i] == 0xa5);
}

void invalid() {
    expectReject({nullptr, FirmwareBytes}, Status::BadFirmware);
    expectReject({bytes, FirmwareBytes - 1}, Status::BadFirmware);
    expectReject({image.backing, FirmwareBytes}, Status::Alias);
    expectReject(fw, Status::BadBuffer);
    puts("PASS GMU runtime missing image, short input, alias and unchanged output");
}

void prepare() {
    assert(stage(fw, image.backing, StageBytes, image.staged) == Status::Ok);
    assert(stageTcm(fw, image.staged, image.tcm) == Status::Ok);
    for (size_t i = 0; i < BackingPages; ++i) image.pages[i] = physical(image.backing + i * PageBytes);
    for (size_t i = 0; i < TablePages; ++i) image.tables[i] = physical(image.words + i * 512);
    assert(buildTables(image.staged, image.frames(), image.words, TableBytes) == Status::Ok);
}

// Walk from the bound root without assuming which frame contains L1.
// Resolve each non-contiguous descriptor PA through the independent oracle.
size_t resolve(uint64_t pa) {
    for (size_t i = 0; i < Count; ++i)
        if (physical(reinterpret_cast<const uint8_t *>(&image) + i * PageBytes) == pa) return i;
    assert(false);
    return Count;
}

const uint8_t *lookup(uint32_t va) {
    uint64_t pa = image.runtime.ttbr0Base;
    for (int shift = 30; shift >= 12; shift -= 9) {
        const size_t page = resolve(pa);
        assert(page >= BackingPages);
        const uint64_t d = image.words[(page - BackingPages) * 512 + ((va >> shift) & 511)];
        assert((d & 3) == 3);
        pa = d & 0xffffff000ull;
    }
    const size_t page = resolve(pa);
    assert(page < BackingPages);
    return image.backing + page * PageBytes + (va & 4095);
}

void replay() {
    size_t reads = 0;
    assert(bindRuntime(fw, image, [&](const void *p) { ++reads; return physical(p); }) == Status::Ok);
    assert(reads == Count);
    const Runtime &r = image.runtime;
    assert(r.ttbr0Base == physical(image.words) && r.ttbr0Base > UINT32_MAX);
    assert(r.tcr == 0x80802019 && r.tcr2 == 0x38011 && r.mair0 == 0xff44);
    assert(r.queueTable.kgslWord == 0x1f985 && r.queueTable.value == 0x60002000);
    assert(r.queueInfo.kgslWord == 0x1f984 && r.queueInfo.value == 1);
    assert(r.vrb.kgslWord == 0x1f9d0 && r.vrb.value == 0x60024000);
    assert(r.core.kgslWord == 0x1f9cf && r.core.value == 0x07090100);
    assert(r.log.kgslWord == 0x1f9cd && r.log.value == 0x6001400f);
    for (unsigned i = 0; i < 77808; i += 4096) {
        const size_t n = 77808 - i < 4096 ? 77808 - i : 4096;
        assert(!memcmp(lookup(0x4000 + i), bytes + 0x2ac + i, n));
    }
    const uint8_t *hfi = lookup(r.queueTable.value);
    assert(hfi == image.backing + 104 * 4096);
    for (unsigned q = 0; q < 17; ++q) {
        const uint32_t start = detail::le32(hfi + 28 + 48 * q);
        const auto *ring = hfi + 0x350 + q * 4096;
        assert(lookup(start) == ring && lookup(start + 4095) == ring + 4095);
    }
    const uint32_t log = r.log.value & ~4095u;
    assert(lookup(log) == hfi + 0x12000 && lookup(log + 65535) == hfi + 0x21fff);
    const auto *vrb = lookup(r.vrb.value);
    assert(detail::le32(vrb) == 1024 && vrb == hfi + 0x22000);
    const uint32_t trace = detail::le32(vrb + 8);
    assert(trace == 0x60025000 && detail::le32(lookup(trace + 32)) == trace);
    assert(detail::le32(lookup(trace + 12)) == 0x4000 && lookup(trace + 0x3fff) == image.backing + StageBytes - 1);
    puts("PASS GMU runtime 36-bit root, external payload, 17 split rings, log and VRB to trace");
}

void rejectStaleFrames() {
    const uint64_t root = image.tables[0];
    image.tables[0] = 0x12345000;
    assert(auditTables(image.staged, image.frames(), image.words, TableBytes) == Status::Ok);
    expectReject(fw, Status::BadBuffer);
    image.tables[0] = root;
    for (size_t stale = 0; stale < Count; ++stale) {
        size_t reads = 0;
        assert(bindRuntime(fw, image, [&](const void *p) -> uint64_t {
            return reads++ == stale ? 0 : physical(p);
        }) == Status::BadBuffer);
        assert(reads == stale + 1);
    }
    image.words[5 * 512 + 40] ^= 4; // Wrong AttrIndx on the final trace page.
    expectReject(fw, Status::BadLayout);
    image.words[5 * 512 + 40] ^= 4;
    image.staged.offsets[8] = UINT32_MAX;
    expectReject(fw, Status::BadLayout);
    image.staged.offsets[8] = StageBytes - TraceBytes;
    puts("PASS GMU runtime stale root, all 149 frame substitutions, bad trace leaf and offset");
}

void rejectCorruption() {
    auto corrupt = [](uint8_t &value, Status status) {
        value ^= 1;
        expectReject(fw, status);
        value ^= 1;
    };
    auto *hfi = image.backing + FirmwareBacking;
    for (unsigned i = 0; i < 210; ++i) corrupt(hfi[4 * i], Status::BadLayout);
    auto *vrb = hfi + 0x22000;
    for (unsigned i = 0; i < 3; ++i) corrupt(vrb[4 * i], Status::BadLayout);
    for (unsigned i = 0; i < 12; ++i) corrupt(vrb[4096 + 4 * i], Status::BadLayout);
    corrupt(bytes[0], Status::BadDigest);
    corrupt(image.backing[77807], Status::BadDigest);
    for (auto &t : image.tcm.transfers) {
        corrupt(image.tcm.data[t.dataOffset], Status::BadDigest);
        t.dataOffset ^= UINT32_MAX;
        expectReject(fw, Status::BadLayout);
        t.dataOffset ^= UINT32_MAX;
        ++t.kgslWord;
        expectReject(fw, Status::BadLayout);
        --t.kgslWord;
    }
    puts("PASS GMU runtime 210 HFI header words, VRB, trace, firmware, external and TCM corruption");
}
} // namespace

int main(int argc, char **argv) {
    if (argc == 1) { invalid(); return 0; }
    assert(argc == 2);
    FILE *file = fopen(argv[1], "rb");
    assert(file && fread(bytes, 1, sizeof(bytes), file) == sizeof(bytes));
    assert(fgetc(file) == EOF && !ferror(file) && fclose(file) == 0);
    prepare();
    replay();
    rejectStaleFrames();
    rejectCorruption();
    assert(bindRuntime(fw, image, physical) == Status::Ok);
    return 0;
}
