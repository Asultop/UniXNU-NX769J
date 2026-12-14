// SPDX-License-Identifier: BSD-2-Clause-Patent
// Offline CPU-only tests. The optional argument is the original local GMU file.
#include "../GmuTables.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

using namespace nx_gpu::gmu;

namespace {
constexpr Iovas io = {0x61234000, 0xc0020000, 0x60002000, 0xc0030000};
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
static_assert(BlockCount == 15 && MetadataCount == 11 && FirmwareExtents == 5 && ExtentCount == 9,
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

static_assert(TableInputBits == 39 && TableMair == 0xff44 && BackingPages == 143 &&
              TablePages == 6 && TableBytes == 0x6000, "private GMU table profile");

void checkTables(const Stage &s) {
    // Independent L1/L2/L3 slots, backing order and privileged RW attributes.
    constexpr uint64_t code = 0xf07, data = 0x0060000000000f07ull, shared = 0x0060000000000f03ull;
    constexpr struct { uint32_t va, pages, table, slot; uint64_t flags; } ranges[] = {
        {0x4000,     19, 2,   4, code},   {0x100000,   27, 2, 256, code},
        {0x200000,   19, 3,   0, code},   {0x300000,   37, 3, 256, code},
        {0x60000000,  2, 5,   0, data},   {0x60002000, 18, 5,   2, shared},
        {0x60014000, 16, 5,  20, shared}, {0x60024000,  1, 5,  36, shared},
        {0x60025000,  4, 5,  37, shared}
    };
    static uint64_t raw[6 * 512 + 2], expected[6 * 512];
    uint64_t *words = raw + 1;
    constexpr size_t frameCount = BackingPages + TablePages;
    uint64_t frames[frameCount];
    uint64_t *tables = frames + BackingPages;
    TableFrames f = {frames, BackingPages, tables, 6, 36};
    auto translate = [&](uint64_t va, uint64_t expectedPa) {
        uint64_t pa = UINT64_MAX;
        assert(walkTables(s, f, words, TableBytes, va, pa) == (expectedPa ? Status::Ok : Status::BadIova));
        assert(pa == (expectedPa ? expectedPa : UINT64_MAX));
    };
    for (unsigned bits = 32; bits <= 36; bits += 4) {
        f.outputBits = bits;
        const uint64_t limit = uint64_t(1) << bits;
        for (size_t i = 0; i < frameCount; ++i) frames[i] = limit / 2 + (i * 47 % 149) * 0x5000;
        frames[BackingPages - 1] = limit - 4096;
        tables[5] = limit - 8192;
        memset(raw, Guard, sizeof(raw));
        assert(buildTables(s, f, words, TableBytes + 8) == Status::Ok);
        assert(raw[0] == 0xa5a5a5a5a5a5a5a5ull && raw[6 * 512 + 1] == raw[0]);
        assert(auditTables(s, f, words, TableBytes) == Status::Ok);
        memset(expected, 0, sizeof(expected));
        expected[0] = tables[1] | 3;
        expected[1] = tables[4] | 3;
        expected[512] = tables[2] | 3;
        expected[513] = tables[3] | 3;
        expected[4 * 512 + 256] = tables[5] | 3;
        unsigned page = 0;
        for (const auto &r : ranges) {
            for (unsigned j = 0; j < r.pages; ++j, ++page) {
                const uint64_t va = r.va + j * 4096;
                expected[r.table * 512 + r.slot + j] = frames[page] | r.flags;
                translate(va, frames[page]);
                translate(va + 4095, frames[page] + 4095);
            }
        }
        assert(page == BackingPages && !memcmp(expected, words, sizeof(expected)));
        translate(s.firstRing, frames[104] + 0x350);
        translate(s.lastRing, frames[120] + 0x350);
        const uint64_t holes[] = {0, 0x3fff, 0x17000, 0xfffff, 0x11b000, 0x1fffff, 0x213000,
                                  0x2fffff, 0x325000, 0x10004000, 0x10007fff, 0x5fffffff, 0x60029000,
                                  0x100004000ull, (1ull << 39) - 1, 1ull << 39, (1ull << 39) | 0x4000,
                                  0xffffff8000004000ull, UINT64_MAX};
        for (uint64_t va : holes) translate(va, 0);
    }

    // The complete image must match even for a lookup in a different branch.
    auto corrupt = [&](size_t slot, uint64_t replacement) {
        uint64_t pa = 17;
        words[slot] = replacement;
        assert(auditTables(s, f, words, TableBytes) == Status::BadLayout);
        assert(walkTables(s, f, words, TableBytes, 0x4000, pa) == Status::BadLayout && pa == 17);
        words[slot] = expected[slot];
    };
    for (size_t slot = 0; slot < 6 * 512; ++slot) corrupt(slot, words[slot] ^ 1);
    corrupt(0, tables[0] | 3);                  // Root cycle.
    corrupt(1, words[0]);                       // Shared child.
    corrupt(512, frames[0] | 3);                // Data as a table.
    corrupt(513, tables[3] | 1);                // L2 block.
    corrupt(511, words[1]);                     // High 39-bit root slot.
    corrupt(2 * 512, words[2 * 512 + 4]);       // ITCM.
    corrupt(3 * 512 + 24, 0x1000 | code);       // Extra valid leaf in a hole.
    corrupt(5 * 512 + 36, 0);                   // Missing VRB.
    corrupt(5 * 512 + 40, 0);                   // Missing end of the trace buffer.
    corrupt(5 * 512 + 2, tables[0] | shared);   // Mapped root frame.
    corrupt(5 * 512 + 3, words[5 * 512 + 2]);   // Aliased HFI page.
    for (unsigned bit = 0; bit < 64; ++bit) {
        corrupt(4 * 512 + 256, words[4 * 512 + 256] ^ (1ull << bit));
        corrupt(5 * 512 + 2, words[5 * 512 + 2] ^ (1ull << bit));
    }
    // Stale but individually valid frame lists must also fail the audit.
    for (unsigned i = 0; i < frameCount; ++i) {
        if (i == BackingPages) continue; // The root PA is external to the descriptors.
        const uint64_t saved = frames[i];
        frames[i] = 0x1000;
        assert(auditTables(s, f, words, TableBytes) == Status::BadLayout);
        frames[i] = saved;
    }

    auto reject = [&](const Stage &staged, TableFrames input, Status error) {
        uint64_t pa = 17;
        assert(buildTables(staged, input, words, TableBytes) == error);
        assert(!memcmp(words, expected, TableBytes));
        assert(auditTables(staged, input, words, TableBytes) == error);
        assert(walkTables(staged, input, words, TableBytes, 0x4000, pa) == error && pa == 17);
    };
    for (unsigned i = 0; i < frameCount; ++i) {
        const uint64_t saved = frames[i];
        frames[i] = 0;
        reject(s, f, Status::BadBuffer);
        frames[i] = saved + 1;
        reject(s, f, Status::BadBuffer);
        frames[i] = 1ull << 36;
        reject(s, f, Status::BadBuffer);
        frames[i] = frames[(i + 1) % frameCount];
        reject(s, f, Status::Alias);
        frames[i] = saved;
    }
    reject(s, {frames, BackingPages - 1, tables, 6, 36}, Status::BadBuffer);
    reject(s, {frames, BackingPages + 1, tables, 6, 36}, Status::BadBuffer);
    reject(s, {frames, BackingPages, tables, 5, 36}, Status::BadBuffer);
    reject(s, {frames, BackingPages, tables, 7, 36}, Status::BadBuffer);
    reject(s, {frames, BackingPages, tables, 6, 32}, Status::BadBuffer);
    reject(s, {frames, BackingPages, tables, 6, 0}, Status::BadGeometry);
    reject(s, {frames, BackingPages, tables, 6, 40}, Status::BadGeometry);
    reject(s, {nullptr, BackingPages, tables, 6, 36}, Status::BadBuffer);
    reject(s, {frames, BackingPages, nullptr, 6, 36}, Status::BadBuffer);
    reject(s, {frames, BackingPages, frames + BackingPages - 1, 6, 36}, Status::Alias);
    reject(s, {words + 1, BackingPages, tables, 6, 36}, Status::Alias);
    reject(s, {frames, BackingPages, words + 512, 6, 36}, Status::Alias);
    assert(buildTables(s, f, nullptr, TableBytes) == Status::BadBuffer);
    assert(buildTables(s, f, words, TableBytes - 1) == Status::BadBuffer);
    assert(buildTables(s, f, words, SIZE_MAX) == Status::BadBuffer);
    auto *unaligned = reinterpret_cast<uint64_t *>(reinterpret_cast<uint8_t *>(words) + 1);
    assert(buildTables(s, f, unaligned, TableBytes) == Status::BadBuffer);
    reject(s, {unaligned, BackingPages, tables, 6, 36}, Status::BadBuffer);
    reject(s, {frames, BackingPages, unaligned, 6, 36}, Status::BadBuffer);
    assert(auditTables(s, f, nullptr, TableBytes) == Status::BadBuffer);
    assert(auditTables(s, f, words, TableBytes - 1) == Status::BadBuffer);
    assert(walkTables(s, f, words, TableBytes, 0x4000, words[1]) == Status::Alias);
    assert(walkTables(s, f, words, TableBytes, 0x4000, tables[5]) == Status::Alias);
    assert(walkTables(s, f, words, TableBytes, 0x4000, frames[1]) == Status::Alias);
    Stage bad = s;
    for (unsigned i = 0; i < ExtentCount; ++i) {
        bad.offsets[i] += 4096;
        reject(bad, f, Status::BadLayout);
        bad = s;
        bad.layout.extents[i].iova += 4096;
        reject(bad, f, Status::BadLayout);
        bad = s;
    }
    bad.layout.blocks[12].payloadOffset++;
    reject(bad, f, Status::BadLayout);
    bad = s;
    bad.layout.extents[0].region = Region::Itcm;
    reject(bad, f, Status::BadLayout);
    bad = s;
    bad.layout.extents[5].use = Use::Firmware;
    reject(bad, f, Status::BadLayout);
    bad = s;
    bad.layout.extents[7].bytes = UINT32_MAX;
    reject(bad, f, Status::BadLayout);
    bad = s;
    ++bad.firstRing;
    reject(bad, f, Status::BadLayout);
    bad = s;
    ++bad.lastRing;
    reject(bad, f, Status::BadLayout);
    assert(auditTables(s, f, words, TableBytes) == Status::Ok);
    puts("PASS GMU 39-bit IOVA, 32/36-bit PA, 143 scattered leaves, 6 tables, 3072 slots, alias and corruption refusals");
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
    // Exercise the full software walker even on hosts without the firmware file.
    Stage synthetic = {};
    synthetic.layout = work;
    assert(detail::place({0x60002000, 0x60014000, 0x60024000, 0x60025000}, synthetic.layout) == Status::Ok);
    for (unsigned i = 1; i < ExtentCount; ++i)
        synthetic.offsets[i] = synthetic.offsets[i - 1] + synthetic.layout.extents[i - 1].bytes;
    synthetic.firstRing = 0x60002350;
    synthetic.lastRing = 0x60012350;
    checkTables(synthetic);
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
            else if (N == 0x10000) assert(raw[i] == 0);
        }
    }
};
Guarded<0x12000> hfi;
Guarded<0x10000> logRam;
Guarded<0x1000> vrb;
Guarded<0x4000> trace;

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
        rejectPlan(fw, {bad, io.log, io.vrb, io.trace}, Status::BadIova);
        rejectPlan(fw, {io.hfi, bad, io.vrb, io.trace}, Status::BadIova);
        rejectPlan(fw, {io.hfi, io.log, bad, io.trace}, Status::BadIova);
        rejectPlan(fw, {io.hfi, io.log, io.vrb, bad}, Status::BadIova);
    }
    rejectPlan(fw, {0x7ffef000, io.log, io.vrb, io.trace}, Status::BadIova);
    rejectPlan(fw, {io.hfi, 0xdfff1000, io.vrb, io.trace}, Status::BadIova);
    const Iovas conflict[] = {
        {0x60000000, io.log, io.vrb, io.trace}, {io.hfi, 0x60001000, io.vrb, io.trace}, {io.hfi, io.log, 0x60001000, io.trace},
        {io.hfi, io.hfi + 0x11000, io.vrb, io.trace}, {io.hfi, io.hfi - 0xf000, io.vrb, io.trace},
        {io.hfi, io.log, io.hfi, io.trace}, {io.hfi, io.log, io.log + 0xf000, io.trace},
        {io.hfi, io.log, io.vrb, io.vrb}, {io.hfi, io.log, io.vrb, io.log - 0x3000}
    };
    for (Iovas bad : conflict) rejectPlan(fw, bad, Status::Conflict);
    Layout l;
    assert(plan(fw, {0x7ffee000, 0xdfff0000, 0x7ffed000, 0x7ffe9000}, l) == Status::Ok);
    assert(plan(fw, {0x60002000, 0x60014000, 0x60024000, 0x60025000}, l) == Status::Ok);
    assert(l.extents[5].use == Use::Hfi && l.extents[7].use == Use::Vrb);
    puts("PASS length, IOVA limits, firmware conflicts, adjacency and atomic rejection");
}

void checkRejection(const Layout &l, const Buffers &b) {
    auto reject = [&](const Layout &layout, const Buffers &buffers, Status error) {
        assert(initHwsched(fw, layout, buffers) == error);
        hfi.check(true);
        logRam.check(true);
        vrb.check(true);
        trace.check(true);
    };
    const Firmware invalid[] = {{nullptr, FirmwareBytes}, {image, FirmwareBytes - 1},
                                {image, FirmwareBytes + 1}, {image, SIZE_MAX}};
    for (Firmware input : invalid) {
        assert(initHwsched(input, l, b) == Status::BadFirmware);
        hfi.check(true);
        logRam.check(true);
        vrb.check(true);
        trace.check(true);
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
    Buffer *const spans[] = {&bad.hfi, &bad.log, &bad.vrb, &bad.trace};
    for (Buffer *span : spans) {
        bad = b;
        Buffer &s = *span;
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
    bad.trace.data = b.vrb.data;
    reject(l, bad, Status::Alias);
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

void checkVrb(const uint8_t *v, const uint8_t *t, uint32_t traceIova) {
    // Independent KGSL stores, including the zero high half at trace + 0x24.
    const uint32_t header[] = {0, 0x40000001, 0x50, 0x4000, 0, 0, 0, 0, traceIova, 0, 5, 1};
    for (unsigned i = 0; i < 0x1000 / 4; ++i)
        assert(detail::le32(v + 4 * i) == (i == 0 ? 1024 : i == 2 ? traceIova : 0));
    for (unsigned i = 0; i < 0x4000 / 4; ++i)
        assert(detail::le32(t + 4 * i) == (i < 12 ? header[i] : 0));
}

void checkWire(uint32_t base, uint32_t traceIova) {
    hfi.check(false);
    logRam.check(false);
    vrb.check(false);
    trace.check(false);
    checkVrb(vrb.raw + 4, trace.raw + 4, traceIova);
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
    for (unsigned i = 0; i < 4; ++i) assert(e[i].lifetime == Lifetime::Caller);
    assert(e[0].iova == io.vrb && e[0].use == Use::Vrb && e[0].bytes == 0x1000);
    assert(e[1].iova == io.hfi && e[1].use == Use::Hfi && e[1].bytes == 0x12000);
    assert(e[2].iova == io.log && e[2].use == Use::Log && e[2].bytes == 0x10000);
    assert(e[1].region == Region::Kernel && e[2].region == Region::KernelExt);
    assert(e[3].iova == io.trace && e[3].use == Use::Trace && e[3].bytes == 0x4000);
    hfi.reset();
    logRam.reset();
    vrb.reset();
    trace.reset();
    const Buffers b = {hfi.buffer(io.hfi), logRam.buffer(io.log), vrb.buffer(io.vrb), trace.buffer(io.trace)};
    checkRejection(layout, b);
    assert(initHwsched(fw, layout, b) == Status::Ok);
    checkWire(uint32_t(io.hfi), uint32_t(io.trace));
    // Exact capacity, different IOVAs and ordering. Replace an existing table.
    const Buffers next = {{0xdffee000, b.hfi.data, 0x12000}, {0x70000000, b.log.data, 0x10000},
                          {0x70010000, b.vrb.data, 0x1000}, {0x70011000, b.trace.data, 0x4000}};
    assert(plan(fw, {next.hfi.iova, next.log.iova, next.vrb.iova, next.trace.iova}, layout) == Status::Ok);
    assert(initHwsched(fw, layout, next) == Status::Ok);
    checkWire(uint32_t(next.hfi.iova), uint32_t(next.trace.iova));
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
    checkTables(staged);
    assert(staged.firstRing == 0x60002350 && staged.lastRing == 0x60012350);
    assert(!memcmp(memory, image + 0x2ac, 77808));
    for (size_t i = 77808; i < FirmwareBacking; ++i) assert(!memory[i]);
    constexpr size_t vrbStart = FirmwareBacking + 0x12000 + 0x10000;
    for (size_t i = FirmwareBacking + RingOffset; i < vrbStart; ++i) assert(!memory[i]);
    checkVrb(memory + vrbStart, memory + vrbStart + 0x1000, 0x60025000);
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
