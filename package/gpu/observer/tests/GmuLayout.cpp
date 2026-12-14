// SPDX-License-Identifier: BSD-2-Clause-Patent
// Offline CPU-only tests. The optional argument is the original local GMU file.
#include "../GmuStage.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

using namespace nx_gpu::gmu;

namespace {
constexpr Iovas io = {0x61234000, 0xc0020000, 0x60002000};
constexpr uint8_t Guard = 0xa5;
alignas(4) uint8_t image[FirmwareBytes + 1];
const Firmware fw = {image, FirmwareBytes};

// Independent geometry from the board file. No firmware data in the fixture.
struct Record { uint32_t header, address, length; Region area; };
constexpr Record records[] = {
    {0x00, 0,          0x001dc, Region::Itcm},
    {0x10, 0x4000,     0x12ff0, Region::Icache},
    {0x20, 0x200,      0x0383c, Region::Itcm},
    {0x30, 0x100000,   0x1ab78, Region::Icache},
    {0x40, 0x200000,   0x12c80, Region::Icache},
    {0x50, 0x300000,   0x24bf8, Region::Icache},
    {0x60, 0x10004000, 0x02eb8, Region::Dtcm},
    {0x70, 0x10007000, 0x00f84, Region::Dtcm},
    {0x80, 0x10007fdc, 0x00018, Region::Dtcm},
    {0x90, 0x60000000, 0x01000, Region::Kernel},
    {0xa0, 0x60001000, 0x01000, Region::Kernel},
    {0xb0, 0,          0x001dc, Region::Itcm},
    {0x29c, 0x4000,    0x12ff0, Region::Icache},
    {0x1329c, 0x10007f98, 0x28, Region::Dtcm},
    {0x132d4, 0x10007fdc, 0x18, Region::Dtcm}
};
static_assert(BlockCount == 15 && MetadataCount == 11 && FirmwareExtents == 5 && ExtentCount == 8,
              "A750 record and allocation counts");

void put(unsigned offset, uint32_t word) {
    for (unsigned i = 0; i < 4; ++i) image[offset + i] = uint8_t(word >> (8 * i));
}

void checkFirmware(const Layout &l) {
    for (unsigned i = 0; i < 15; ++i) {
        const Record &r = records[i];
        const Block &b = l.blocks[i];
        assert(b.address == r.address && b.payloadOffset == r.header + 16 && b.region == r.area);
        assert(b.bytes == (i < 11 ? 0 : r.length));
        assert(b.type == (i < 9 ? 1u : i < 11 ? 7u : 0xefbeaddeu));
        assert(b.value == (i < 11 ? r.length : 0xefbeaddeu));
    }
    assert(l.externalBytes == 77808 && l.tcmBytes == 540);
    constexpr uint32_t starts[] = {0x4000, 0x100000, 0x200000, 0x300000, 0x60000000};
    constexpr uint32_t pages[] = {19, 27, 19, 37, 2};
    unsigned total = 0;
    for (unsigned i = 0; i < 5; ++i) {
        const Extent &e = l.extents[i];
        assert(e.iova == starts[i] && e.bytes == pages[i] * 4096);
        assert(e.region == (i == 4 ? Region::Kernel : Region::Icache));
        assert(e.use == Use::Firmware);
        assert(e.lifetime == (i == 4 ? Lifetime::Persistent : Lifetime::Prealloc));
        total += e.bytes;
    }
    assert(total == 104 * 4096);
}

void checkParser() {
    for (unsigned i = 0; i < 15; ++i) {
        const Record &r = records[i];
        put(r.header, r.address);
        put(r.header + 4, i < 11 ? 0 : r.length);
        put(r.header + 8, i < 9 ? 1 : i < 11 ? 7 : 0xefbeadde);
        put(r.header + 12, i < 11 ? r.length : 0xefbeadde);
    }
    Layout work = {}, out = {};
    assert(detail::decode(fw, work) && detail::reservations(work));
    checkFirmware(work);
    assert(plan(fw, io, out) == Status::BadDigest); // Correct geometry alone cannot authorize a plan.
    assert(detail::region(0x10007ffc, 4) == Region::Dtcm);
    assert(detail::region(0x10008000, 4) == Region::Invalid);
    assert(detail::region(0xdffffffc, 4) == Region::KernelExt);
    assert(detail::region(0xdffffffc, 8) == Region::Invalid);
    assert(!detail::decode({nullptr, FirmwareBytes}, work));
    for (const Record &r : records)
        assert(!detail::decode({image, r.header + 15}, work));
    assert(!detail::decode({image, FirmwareBytes - 1}, work));
    assert(!detail::decode({image, FirmwareBytes + 1}, work));

    const struct { unsigned offset; uint32_t bad, original; } errors[] = {
        {0x10, 0x4001, 0x4000}, {0x10, 0xfffffffc, 0x4000}, {0x1c, 0, 0x12ff0},
        {0x18, 8, 1}, {0x14, 4, 0}, {0x0c, 0x4004, 0x1dc}, {0xb4, UINT32_MAX, 0x1dc},
        {0x2a0, 3, 0x12ff0}, {0x2a4, 0, 0xefbeadde}, {0x132d8, 0, 0x18},
        {0x132d4, 0x10007f9c, 0x10007fdc}, {0x132d4, 0x10007ffc, 0x10007fdc}
    };
    for (const auto &e : errors) {
        put(e.offset, e.bad);
        assert(!detail::decode(fw, work));
        put(e.offset, e.original);
    }
    put(0x29c, 0x18000); // A valid I-cache address in a hole.
    assert(detail::decode(fw, work) && !detail::reservations(work));
    put(0x29c, 0x4000);
    assert(detail::decode(fw, work));
    // Reversed order, two partially occupied pages, adjacent mixed lifetimes.
    work.blocks[9].address = 0x60001ffc;
    work.blocks[9].value = 4;
    work.blocks[10].address = 0x60000004;
    work.blocks[10].value = 4;
    work.blocks[10].type = 1;
    assert(detail::reservations(work));
    assert(work.extents[4].iova == 0x60000000 && work.extents[4].bytes == 8192);
    assert(work.extents[4].lifetime == Lifetime::Persistent);
    work.blocks[10].value = 0x1000; // Shared page, contained persistent range.
    assert(detail::reservations(work) && work.extents[4].bytes == 8192);
    assert(work.extents[4].lifetime == Lifetime::Persistent);
    puts("PASS synthetic geometry, malformed headers, coverage, sorting and lifetime");
}

void checkSha() {
    // Standard 56-byte test vector exercises the second padding block.
    const uint8_t message[] = "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    const uint8_t expected[] = {
        0x24, 0x8d, 0x6a, 0x61, 0xd2, 0x06, 0x38, 0xb8, 0xe5, 0xc0, 0x26, 0x93, 0x0c, 0x3e, 0x60, 0x39,
        0xa3, 0x3c, 0xe4, 0x59, 0x64, 0xff, 0x21, 0x67, 0xf6, 0xec, 0xed, 0xd4, 0x19, 0xdb, 0x06, 0xc1
    };
    uint8_t actual[32];
    detail::sha256(message, sizeof(message) - 1, actual);
    assert(!memcmp(actual, expected, sizeof(actual)));
}

// Distinct canaries protect both ends, including capacity beyond logical bytes.
template <size_t N> struct Guarded {
    alignas(4) uint8_t raw[4 + N + 8];
    void reset() { memset(raw, Guard, sizeof(raw)); }
    Buffer buffer(uint64_t address) { return {address, raw + 4, N + 4}; }
    void check(bool untouched) const {
        for (size_t i = 0; i < sizeof(raw); ++i) {
            if (untouched || i < 4 || i >= 4 + N) assert(raw[i] == Guard);
            else if (N != 0x12000) assert(raw[i] == 0);
        }
    }
};
Guarded<0x12000> hfi;
Guarded<0x10000> logRam;
Guarded<0x1000> vrb;

void rejectPlan(Firmware input, Iovas addresses, Status expected) {
    Layout out;
    memset(&out, Guard, sizeof(out));
    assert(plan(input, addresses, out) == expected);
    const auto *p = reinterpret_cast<const uint8_t *>(&out);
    for (size_t i = 0; i < sizeof(out); ++i) assert(p[i] == Guard);
}

void checkAddresses() {
    rejectPlan({nullptr, FirmwareBytes}, io, Status::BadFirmware);
    rejectPlan({image, FirmwareBytes - 1}, io, Status::BadFirmware);
    rejectPlan({image, FirmwareBytes + 1}, io, Status::BadFirmware);
    rejectPlan({image, SIZE_MAX}, io, Status::BadFirmware);
    rejectPlan({reinterpret_cast<const uint8_t *>(UINTPTR_MAX - 3), FirmwareBytes}, io, Status::BadFirmware);
    static struct { Layout l; uint8_t tail[FirmwareBytes]; } alias = {};
    assert(plan({reinterpret_cast<const uint8_t *>(&alias), FirmwareBytes}, io, alias.l) == Status::Alias);
    const uint64_t outside[] = {0, 0x4000, 0x10004000, 0x6000a001, 0x80000000, 0xbffff000,
                                0xe0000000, 0xfffff000, 0x161234000ull, UINT64_MAX};
    for (uint64_t bad : outside) {
        rejectPlan(fw, {bad, io.log, io.vrb}, Status::BadIova);
        rejectPlan(fw, {io.hfi, bad, io.vrb}, Status::BadIova);
        rejectPlan(fw, {io.hfi, io.log, bad}, Status::BadIova);
    }
    rejectPlan(fw, {0x7ffef000, io.log, io.vrb}, Status::BadIova);
    rejectPlan(fw, {io.hfi, 0xdfff1000, io.vrb}, Status::BadIova);
    const Iovas conflict[] = {
        {0x60000000, io.log, io.vrb}, {io.hfi, 0x60001000, io.vrb}, {io.hfi, io.log, 0x60001000},
        {io.hfi, io.hfi + 0x11000, io.vrb}, {io.hfi, io.hfi - 0xf000, io.vrb},
        {io.hfi, io.log, io.hfi}, {io.hfi, io.log, io.log + 0xf000}
    };
    for (Iovas bad : conflict) rejectPlan(fw, bad, Status::Conflict);
    Layout l;
    assert(plan(fw, {0x7ffee000, 0xdfff0000, 0x7ffed000}, l) == Status::Ok);
    assert(plan(fw, {0x60002000, 0x60014000, 0x60024000}, l) == Status::Ok);
    assert(l.extents[5].use == Use::Hfi && l.extents[7].use == Use::Vrb);
    puts("PASS length, IOVA limits, firmware conflicts, adjacency and atomic rejection");
}

void checkRejection(const Layout &l, const Buffers &b) {
    auto reject = [&](const Layout &layout, const Buffers &buffers, Status error) {
        assert(initHwsched(fw, layout, buffers) == error);
        hfi.check(true);
        logRam.check(true);
        vrb.check(true);
    };
    const Firmware invalid[] = {{nullptr, FirmwareBytes}, {image, FirmwareBytes - 1},
                                {image, FirmwareBytes + 1}, {image, SIZE_MAX}};
    for (Firmware input : invalid) {
        assert(initHwsched(input, l, b) == Status::BadFirmware);
        hfi.check(true);
        logRam.check(true);
        vrb.check(true);
    }
    reject({}, b, Status::BadLayout);
    Layout changed = l;
    changed.extents[4].lifetime = Lifetime::Prealloc;
    reject(changed, b, Status::BadLayout);
    changed = l;
    changed.extents[6].bytes = 0x4000;
    reject(changed, b, Status::BadLayout);
    changed = l;
    changed.blocks[12].payloadOffset = UINT32_MAX;
    reject(changed, b, Status::BadLayout);
    Buffers bad = b;
    bad.hfi.iova += 4096;
    reject(l, bad, Status::BadLayout);
    bad.hfi.iova = b.vrb.iova;
    reject(l, bad, Status::Conflict);
    bad = b;
    bad.hfi.bytes = 0x4000;
    reject(l, bad, Status::BadBuffer);
    bad.hfi.bytes = 0x11358;
    reject(l, bad, Status::BadBuffer);
    for (unsigned i = 0; i < 3; ++i) {
        bad = b;
        Buffer &s = i == 0 ? bad.hfi : i == 1 ? bad.log : bad.vrb;
        const Buffer original = s;
        s.iova += 1;
        reject(l, bad, Status::BadIova);
        s = original;
        s.bytes -= 5; // One byte short.
        reject(l, bad, Status::BadBuffer);
        s.bytes = SIZE_MAX;
        reject(l, bad, Status::BadBuffer);
        s = original;
        s.data = nullptr;
        reject(l, bad, Status::BadBuffer);
        s.data = static_cast<uint8_t *>(original.data) + 1;
        reject(l, bad, Status::BadBuffer);
        s.data = reinterpret_cast<void *>(UINTPTR_MAX - 3);
        reject(l, bad, Status::BadBuffer);
        s.data = image + 4;
        reject(l, bad, Status::Alias);
    }
    bad = b;
    bad.vrb.data = hfi.raw + 0x12000;
    reject(l, bad, Status::Alias);
    bad.vrb.data = b.log.data;
    reject(l, bad, Status::Alias);
    bad.vrb.data = &bad;
    reject(l, bad, Status::Alias);
    bad.vrb.data = &changed;
    reject(changed, bad, Status::Alias);
    // Same-length edits after planning. The data header and payload are independent checks.
    for (const Record &r : records) {
        const unsigned offset = r.header + (r.header < 0xb0 ? 8 : 16);
        image[offset] ^= 1;
        rejectPlan(fw, io, Status::BadDigest);
        reject(l, b, Status::BadDigest);
        image[offset] ^= 1;
    }
    puts("PASS changed firmware, stale plans, short or aliased buffers, no partial writes");
}

void checkWire(uint32_t base) {
    hfi.check(false);
    logRam.check(false);
    vrb.check(false);
    // Every word, including the table alignment gap, indices, rings and page tail.
    const uint32_t header[] = {0, 210, 6, 12, 17, 17};
    const uint32_t priority[] = {0,0,0,0,0,0,0,1,1,1,1,2,2,2,3,3,4};
    for (unsigned i = 0; i < 0x12000 / 4; ++i) {
        uint32_t expected = 0;
        if (i < 6) expected = header[i];
        else if (i < 210) {
            const unsigned q = (i - 6) / 12;
            switch ((i - 6) % 12) {
                case 0: expected = 1; break;
                case 1: expected = base + 0x350 + q * 0x1000; break;
                case 2: expected = q + priority[q] * 256; break;
                case 3: expected = 1024; break;
            }
        }
        for (unsigned j = 0; j < 4; ++j) assert(hfi.raw[4 + 4 * i + j] == uint8_t(expected >> (8 * j)));
    }
}

void checkLocal(const char *path) {
    FILE *fp = fopen(path, "rb");
    assert(fp && fread(image, 1, sizeof(image), fp) == FirmwareBytes && feof(fp) && !ferror(fp));
    assert(fclose(fp) == 0);
    Layout layout;
    assert(plan(fw, io, layout) == Status::Ok);
    checkFirmware(layout);
    checkAddresses();
    const Extent *e = layout.extents + 5;
    for (unsigned i = 0; i < 3; ++i) assert(e[i].lifetime == Lifetime::Caller);
    assert(e[0].iova == io.vrb && e[0].use == Use::Vrb && e[0].bytes == 0x1000);
    assert(e[1].iova == io.hfi && e[1].use == Use::Hfi && e[1].bytes == 0x12000);
    assert(e[2].iova == io.log && e[2].use == Use::Log && e[2].bytes == 0x10000);
    assert(e[1].region == Region::Kernel && e[2].region == Region::KernelExt);
    hfi.reset();
    logRam.reset();
    vrb.reset();
    const Buffers b = {hfi.buffer(io.hfi), logRam.buffer(io.log), vrb.buffer(io.vrb)};
    checkRejection(layout, b);
    assert(initHwsched(fw, layout, b) == Status::Ok);
    checkWire(uint32_t(io.hfi));
    // Exact capacity, different IOVAs and ordering. Replace an existing table.
    const Buffers next = {{0xdffee000, b.hfi.data, 0x12000}, {0x70000000, b.log.data, 0x10000},
                          {0x70010000, b.vrb.data, 0x1000}};
    assert(plan(fw, {next.hfi.iova, next.log.iova, next.vrb.iova}, layout) == Status::Ok);
    assert(initHwsched(fw, layout, next) == Status::Ok);
    checkWire(uint32_t(next.hfi.iova));
    assert(detail::pinned(fw));
    alignas(4) static uint8_t memory[StageBytes + 4];
    Stage staged = {};
    memset(memory, Guard, sizeof(memory));
    assert(stage(fw, memory, StageBytes - 1, staged) == Status::BadBuffer);
    assert(stage(fw, memory + 1, StageBytes, staged) == Status::BadBuffer);
    assert(stage({memory, FirmwareBytes}, memory, StageBytes, staged) == Status::Alias);
    image[128] ^= 1;
    assert(stage(fw, memory, StageBytes, staged) == Status::BadDigest);
    image[128] ^= 1;
    for (uint8_t byte : memory) assert(byte == Guard);
    assert(stage(fw, memory, sizeof(memory), staged) == Status::Ok);
    checkFirmware(staged.layout);
    assert(staged.firstRing == 0x60002350 && staged.lastRing == 0x60012350);
    assert(!memcmp(memory, image + 0x2ac, 77808));
    for (size_t i = 77808; i < FirmwareBacking; ++i) assert(!memory[i]);
    for (size_t i = FirmwareBacking + RingOffset; i < StageBytes; ++i) assert(!memory[i]);
    for (size_t i = StageBytes; i < sizeof(memory); ++i) assert(memory[i] == Guard);
    puts("PASS pinned GMU 15 blocks, 5 firmware extents, 77808 external + 540 TCM bytes, 17 rings in 0x12000");
}
} // namespace

int main(int argc, char **argv) {
    assert(argc == 1 || argc == 2);
    checkSha();
    if (argc == 2) checkLocal(argv[1]);
    else checkParser();
    return 0;
}
