// SPDX-License-Identifier: MIT
// Private, inactive NX769J GMU stage-1 tables. See docs/official-gmu-smmu.md.
// Adapted from ArmSmmu4K.c and ArmSmmu4KAudit.c in UniXNU-houji-lonzzi
// 99beb109d66d24d3a1780901cb8958ec3fb24b06, houji-ufs-root/vendor/ArmSmmu4K.
// Descriptor policy follows houji-ufs-root/GpuFirmwareMemory.h.
/*
MIT License

Copyright (c) 2026 ArmSmmu4K contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
#pragma once
#include "GmuStage.h"

namespace nx_gpu { namespace gmu {

constexpr unsigned TableInputBits = 39;
constexpr uint64_t TableMair = 0xff44; // AttrIndx 0 Normal NC, 1 Normal WB/WA.
constexpr size_t BackingPages = StageBytes / PageBytes;
constexpr size_t TablePages = 6; // One L1, two L2, three L3.
constexpr size_t TableBytes = TablePages * PageBytes;
static_assert(PageBytes == 4096 && StageBytes == 143 * PageBytes, "70900 stage geometry");

// One physical byte address per 4 KiB in CPU buffer order, including on
// hosts with larger pages. tables[0] is the root. No contiguity is assumed.
struct TableFrames {
    const uint64_t *backing;
    size_t backingCount;
    const uint64_t *tables;
    size_t tableCount;
    unsigned outputBits; // Supported stage-1 output sizes here are 32 and 36.
};

namespace detail {

constexpr size_t Entries = PageBytes / sizeof(uint64_t);

// Reconstruct the pinned file geometry independently of the supplied Stage.
// Only stage() authenticates the firmware and populates the backing bytes.
inline bool tableStage(const Stage &s) {
    static constexpr struct { uint32_t address, bytes; } records[] = {
        {0, 0x1dc}, {0x4000, 0x12ff0}, {0x200, 0x383c}, {0x100000, 0x1ab78},
        {0x200000, 0x12c80}, {0x300000, 0x24bf8}, {0x10004000, 0x2eb8},
        {0x10007000, 0xf84}, {0x10007fdc, 0x18}, {0x60000000, 0x1000},
        {0x60001000, 0x1000}, {0, 0x1dc}, {0x4000, 0x12ff0},
        {0x10007f98, 0x28}, {0x10007fdc, 0x18}
    };
    static_assert(sizeof(records) / sizeof(records[0]) == BlockCount && MetadataCount == 11,
                  "70900 allocation and payload records");
    Layout expected = {};
    uint32_t offset = 0;
    for (unsigned i = 0; i < BlockCount; ++i) {
        const auto &r = records[i];
        const bool meta = i < MetadataCount;
        const uint32_t type = meta ? (i < 9 ? 1u : 7u) : 0xefbeaddeu;
        Block &b = expected.blocks[i];
        b = {r.address, meta ? 0u : r.bytes, type, meta ? r.bytes : type,
             offset + 16, region(r.address, r.bytes)};
        offset = b.payloadOffset + b.bytes;
        if (isTcm(b.region)) expected.tcmBytes += b.bytes;
        else expected.externalBytes += b.bytes;
    }
    constexpr Iovas io = {0x60002000, 0x60014000, 0x60024000, 0x60025000};
    if (offset != FirmwareBytes || !reservations(expected) || place(io, expected) != Status::Ok ||
        !sameLayout(expected, s.layout)) return false;
    size_t used = 0;
    for (unsigned i = 0; i < ExtentCount; ++i) {
        if (s.offsets[i] != used) return false;
        used += expected.extents[i].bytes;
    }
    return used == StageBytes && s.firstRing == io.hfi + RingOffset &&
           s.lastRing == s.firstRing + (QueueCount - 1) * RingBytes;
}

inline Status tableInputs(const Stage &s, TableFrames f, const uint64_t *words, size_t capacity,
                          const uint64_t *result = nullptr) {
    if (f.outputBits != 32 && f.outputBits != 36) return Status::BadGeometry;
    if (f.backingCount != BackingPages || f.tableCount != TablePages || capacity < TableBytes)
        return Status::BadBuffer;
    const struct { const void *data; size_t bytes, alignment; } spans[] = {
        {words, capacity, 8}, {&s, sizeof(s), alignof(Stage)},
        {f.backing, BackingPages * sizeof(uint64_t), alignof(uint64_t)},
        {f.tables, TablePages * sizeof(uint64_t), alignof(uint64_t)}
    };
    for (unsigned i = 0; i < sizeof(spans) / sizeof(spans[0]); ++i) {
        const auto &a = spans[i];
        if (!validSpan(a.data, a.bytes) || reinterpret_cast<uintptr_t>(a.data) % a.alignment)
            return Status::BadBuffer;
        if (result && aliases(a.data, a.bytes, result, sizeof(*result))) return Status::Alias;
        for (unsigned j = 0; j < i; ++j)
            if (aliases(a.data, a.bytes, spans[j].data, spans[j].bytes)) return Status::Alias;
    }
    const uint64_t limit = uint64_t(1) << f.outputBits;
    auto frame = [&](size_t i) { return i < BackingPages ? f.backing[i] : f.tables[i - BackingPages]; };
    for (size_t i = 0; i < BackingPages + TablePages; ++i) {
        const uint64_t pa = frame(i);
        if (!pa || (pa & (PageBytes - 1)) || pa >= limit) return Status::BadBuffer;
        for (size_t j = 0; j < i; ++j) if (pa == frame(j)) return Status::Alias;
    }
    return tableStage(s) ? Status::Ok : Status::BadLayout;
}

inline uint64_t leafFlags(const Extent &e) {
    // Privileged RW, inner shareable, AF, nG. Only I-cache can execute.
    constexpr uint64_t page = 3 | (3u << 8) | (1u << 10) | (1u << 11);
    constexpr uint64_t xn = uint64_t(3) << 53; // PXN and UXN
    return page | (e.use == Use::Firmware ? 4u : 0u) | (e.region == Region::Icache ? 0 : xn);
}

} // namespace detail

// Caller owns stable, disjoint, inactive RAM and supplies the true frame
// lists. words is native uint64_t storage aligned to 8 bytes. No allocation,
// cache maintenance, publication or hardware access. Failure writes nothing.
inline Status buildTables(const Stage &s, TableFrames f, uint64_t *words, size_t capacityBytes) {
    const Status status = detail::tableInputs(s, f, words, capacityBytes);
    if (status != Status::Ok) return status;

    // Assign children in increasing IOVA, depth first. Each pinned extent
    // fits one L3. Check all parent slots and the budget before clearing RAM.
    size_t parent[TablePages] = {}, leaf[ExtentCount] = {};
    size_t next = 1, l2 = 0;
    uint64_t prev = UINT64_MAX;
    for (unsigned i = 0; i < ExtentCount; ++i) {
        const Extent &e = s.layout.extents[i];
        const uint64_t va = e.iova;
        if ((va >> 21) != ((va + e.bytes - 1) >> 21)) return Status::BadGeometry;
        if ((va >> 30) != (prev >> 30)) {
            if (next == TablePages) return Status::BadGeometry;
            l2 = next++;
            parent[l2] = size_t(va >> 30);
        }
        if ((va >> 21) != (prev >> 21)) {
            if (next == TablePages) return Status::BadGeometry;
            parent[next++] = l2 * detail::Entries + ((va >> 21) & 511);
        }
        leaf[i] = (next - 1) * detail::Entries + ((va >> 12) & 511);
        prev = va;
    }
    if (next != TablePages) return Status::BadGeometry;
    for (size_t i = 0; i < TablePages * detail::Entries; ++i) words[i] = 0;
    for (size_t i = 1; i < TablePages; ++i) words[parent[i]] = f.tables[i] | 3;
    for (unsigned i = 0; i < ExtentCount; ++i) {
        const Extent &e = s.layout.extents[i];
        for (size_t j = 0; j < e.bytes / PageBytes; ++j)
            words[leaf[i] + j] = f.backing[s.offsets[i] / PageBytes + j] | detail::leafFlags(e);
    }
    return Status::Ok;
}

namespace detail {

struct TableWalk {
    const Stage &stage;
    TableFrames frames;
    const uint64_t *words;
    uint64_t target, found;
    size_t next, pages;
    unsigned extent;

    // Follow only exact child descriptors in the builder's frame order.
    // Each page is visited once. No descriptor is ever used as a CPU pointer.
    template<unsigned Shift> bool visit(size_t table, uint64_t base) {
        const size_t before = pages;
        for (size_t i = 0; i < Entries; ++i) {
            const uint64_t d = words[table * Entries + i];
            if (!d) continue;
            const uint64_t va = base | (uint64_t(i) << Shift);
            if constexpr (Shift > 12) {
                if (next == TablePages || d != (frames.tables[next] | 3)) return false;
                const size_t child = next++;
                if (!visit<Shift - 9>(child, va)) return false;
            } else {
                if (extent == ExtentCount || pages == BackingPages) return false;
                const Extent &e = stage.layout.extents[extent];
                const size_t offset = pages * PageBytes - stage.offsets[extent];
                if (va != e.iova + offset || d != (frames.backing[pages] | leafFlags(e))) return false;
                if (target >= va && target - va < PageBytes) {
                    const uint64_t frameMask = (uint64_t(1) << frames.outputBits) - PageBytes;
                    found = (d & frameMask) | (target - va);
                }
                ++pages;
                if (offset + PageBytes == e.bytes) ++extent;
            }
        }
        return pages != before; // No empty branches.
    }
};

inline Status inspectTables(const Stage &s, TableFrames f, const uint64_t *words, size_t capacity,
                            uint64_t iova, uint64_t *pa) {
    if (iova >= (uint64_t(1) << TableInputBits)) return Status::BadIova;
    const Status status = tableInputs(s, f, words, capacity, pa);
    if (status != Status::Ok) return status;
    TableWalk walk = {s, f, words, iova, 0, 1, 0, 0};
    if (!walk.visit<30>(0, 0) || walk.next != TablePages || walk.pages != BackingPages ||
        walk.extent != ExtentCount) return Status::BadLayout;
    if (pa) {
        if (!walk.found) return Status::BadIova;
        *pa = walk.found;
    }
    return Status::Ok;
}

} // namespace detail

inline Status auditTables(const Stage &s, TableFrames f, const uint64_t *words, size_t capacityBytes) {
    return detail::inspectTables(s, f, words, capacityBytes, 0, nullptr);
}

// Check the entire tree, including holes, before returning a byte address.
// A failed lookup leaves pa untouched. TCM and padding outside extents fault.
inline Status walkTables(const Stage &s, TableFrames f, const uint64_t *words, size_t capacityBytes,
                         uint64_t iova, uint64_t &pa) {
    return detail::inspectTables(s, f, words, capacityBytes, iova, &pa);
}

}} // namespace nx_gpu::gmu
