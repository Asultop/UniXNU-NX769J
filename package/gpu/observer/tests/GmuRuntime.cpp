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
    using namespace nx_gpu::hfi;
    uint32_t ring[Capacity] = {}, request = 7;
    const uint32_t core[] = {0x0e, 0};
    Cursor pos{4, 0};
    assert(!enqueuePrivate(ring, pos, core, 2, 1, request) && !ring[0] && request == 7);
    assert(!enqueuePrivate(ring, pos, ring, 2, 1, request));
    assert(!prepare({}, 0x10e, 2, 1, request) && !prepare({}, 1, 256, 1, request));
    assert(!prepare({1, 4}, 1, 1, 1, request) && !prepare({0, 1024}, 1, 1, 1, request));
    request = 0x10020e;
    for (unsigned n = 0; n <= 255; ++n) {
        ring[0] = 0x10000 | n << 8;
        ring[1] = request;
        Cursor reply{0, 4};
        const Reply want = n < 3 || n > 19 ? Reply::Invalid : n > 4 ? Reply::Partial : Reply::Accepted;
        assert(acknowledge(ring, reply, request) == want);
        assert(reply.read == (want == Reply::Accepted ? 4u : 0u));
    }
    ring[0] = 0x300;
    Cursor reply{0, 4};
    assert(acknowledge(ring, reply, request) == Reply::Invalid && !reply.read);
    reply = {};
    assert(acknowledge(ring, reply, request) == Reply::Empty);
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

void rejectStaleCommands() {
    assert(verifyRuntime(fw, image, physical));
    auto corrupt = [](uint32_t &word) {
        word ^= 1;
        assert(!verifyRuntime(fw, image, physical));
        word ^= 1;
    };
    auto &r = image.runtime;
    assert(r.performance.words[0] == 0x3a0f && r.performance.words[57] == 625000);
    assert(r.lowest.header == 0x1e && r.lowest.performance == 1 && r.lowest.bandwidth == 0xffff0001);
    using namespace nx_gpu::hfi;
    uint32_t ring[Capacity] = {};
    const uint32_t headers[] = {0x3a0f, 0xa003, 0x20e, 0x41e, 0x4507};
    static_assert(sizeof(headers) / sizeof(headers[0]) == Runtime::Packets, "all private packet types");
    assert(r.acd.words[2] == 0x5ffe && r.acd.words[4] == 13);
    assert(r.acd.words[5] == 0xc82f5ffd && r.acd.words[17] == 0x882a5ffd);
    for (auto &word : r.acd.words) corrupt(word);
    for (unsigned i = 0; i < Runtime::Packets; ++i) {
        assert(headers[i] == r.headers[i]);
        corrupt(r.headers[i]);
        Cursor pos{1020, 1020};
        uint32_t request = 0;
        assert(r.command(Runtime::Packet(i), ring, pos, 9, request));
        assert(request == (headers[i] | 9u << 20) && ring[1020] == request);
        const unsigned n = headers[i] >> 8;
        assert(pos.write == (1020 + padded(n)) % Capacity);
        for (unsigned j = 1; j < n; ++j) {
            const uint32_t vote[] = {0, 1, 1, 0xffff0001};
            const auto value = i == Runtime::Performance ? r.performance.words[j] :
                               i == Runtime::Bandwidth ? r.bus.words[j] : i == Runtime::CoreStart ? 0 :
                               i == Runtime::AcdTable ? r.acd.words[j] : vote[j];
            assert(ring[(1020 + j) % Capacity] == value);
        }
        for (unsigned j = n; j < padded(n); ++j) assert(ring[(1020 + j) % Capacity] == Padding);
    }
    Cursor ctl{};
    uint32_t request = 0;
    for (unsigned i = 0; i < nx_gpu::features::Count; ++i) {
        const unsigned first = ctl.write;
        namespace f = nx_gpu::features;
        const auto feature = f::Request(i);
        const auto early = f::Phase::BeforeCore, late = f::Phase::AfterPreemption;
        assert(!Runtime::control(feature, feature == f::Lpac ? early : late, true, ring, ctl, i, request));
        if (feature == f::Lpac) assert(!Runtime::control(feature, late, false, ring, ctl, i, request));
        assert(ctl.write == first);
        assert(Runtime::control(feature, feature == f::Lpac ? late : early, true, ring, ctl, i, request));
        const auto &msg = nx_gpu::features::Controls[i];
        assert(request == ((i << 20) | 0x400 | msg[0]) && ring[first] == request);
        assert(ctl.write == first + 4 && !memcmp(&ring[first + 1], msg + 1, 12));
    }
    namespace f = nx_gpu::features;
    assert(!Runtime::control(f::Count, f::Phase::BeforeCore, true, ring, ctl, 0, request));
    f::CpInit cp{};
    assert(!f::cpInit(f::Engine::Lpac, false, true, 0x1000, cp));
    assert(!f::cpInit(f::Engine::Main, false, true, 0, cp));
    assert(!f::cpInit(f::Engine::Main, false, false, 0x1fff, cp));
    assert(!f::cpInit(f::Engine(2), true, true, 0x1000, cp));
    for (auto value : cp.words) assert(!value);
    assert(f::cpInit(f::Engine::Main, false, false, 0x1234567000ull, cp));
    assert(cp.words[0] == 0x83 && cp.words[4] == 0x94b && cp.words[8] == 0x34567000 && cp.words[9] == 0x12);
    assert(f::cpInit(f::Engine::Lpac, true, true, 0x1234567000ull, cp));
    Cursor cpPos{1020, 1020};
    assert(enqueuePrivate(ring, cpPos, cp.words, f::CpWords, 1, request));
    assert(request == 0x100b87 && cpPos.write == 8 && ring[0] == 0x14b && ring[7] == Padding);
    for (auto &word : r.performance.words) corrupt(word);
    assert(r.bus.words[0] == 3 && r.bus.words[1] == 10 && r.bus.words[6] == 0x50030);
    assert(r.bus.words[12] == 0x40000000 && r.bus.words[18] == 0x60004001);
    assert(r.bus.words[74] == 0x60000000 && r.bus.words[82] == 0x60000004);
    for (auto &word : r.bus.words) corrupt(word);
    corrupt(r.lowest.header);
    corrupt(r.lowest.ack);
    corrupt(r.lowest.performance);
    corrupt(r.lowest.bandwidth);
    for (unsigned q = 0; q < QueueCount; ++q) {
        auto &last = image.backing[FirmwareBacking + RingOffset + (q + 1) * RingBytes - 1];
        last = 1;
        assert(!verifyRuntime(fw, image, physical));
        last = 0;
    }
    assert(verifyRuntime(fw, image, physical));
    puts("PASS GMU runtime 58 performance words, 160 bandwidth words, four DCVS words and 17 cold rings");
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
    rejectStaleCommands();
    rejectStaleFrames();
    rejectCorruption();
    assert(bindRuntime(fw, image, physical) == Status::Ok);
    return 0;
}
