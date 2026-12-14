// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J A750, docs/official-gmu-smmu.md. Adapted from giulia_gpu_firmware.h
// and giulia_gpu_memory.h. GmuHwsched.h adapts giulia_gpu_hfi.h.
// tycykp/UniXNU-OnePlus-Ace5 aaa100d19f6fb14e5897a7e496edf7838d4d4e9f
// via UniXNU-houji-lonzzi 99beb109d66d24d3a1780901cb8958ec3fb24b06,
// kernel/overlay/iokit/Kernel/houji-ufs-root/vendor/Ace5Gmu.
/*
Copyright (c) 2026, UniXNU contributors. All rights reserved.

SPDX-License-Identifier: BSD-2-Clause-Patent

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice,
   this list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

Subject to the terms and conditions of this license, each copyright holder
and contributor hereby grants to those receiving rights under this license
a perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable
(except for failure to satisfy the conditions of this license) patent
license to make, have made, use, offer to sell, sell, import, and otherwise
transfer this software, where such license applies only to those patent
claims, already acquired or hereafter acquired, licensable by such copyright
holder or contributor that are necessarily infringed by:

(a) their Contribution(s) (the licensed copyrights of copyright holders and
    non-copyrightable additions of contributors, in source or binary form)
    alone; or

(b) combination of their Contribution(s) with the work of authorship to
    which such Contribution(s) was added by such copyright holder or
    contributor, if, at the time the Contribution is added, such addition
    causes such combination to be necessarily infringed. The patent license
    shall not apply to any other combinations which include the
    Contribution.

Except as expressly stated above, no rights or licenses from any copyright
holder or contributor is granted under this license, whether expressly, by
implication, estoppel or otherwise.

DISCLAIMER

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDERS OR CONTRIBUTORS BE
LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.
*/
#pragma once
#include "GmuSha256.h"

namespace nx_gpu { namespace gmu {

constexpr uint32_t FirmwareBytes = 78588, PageBytes = 4096;
constexpr uint32_t HfiBytes = 0x12000, LogBytes = 0x10000, VrbBytes = 0x1000, TraceBytes = 0x4000;
constexpr unsigned BlockCount = 15, MetadataCount = 11;
constexpr unsigned FirmwareExtents = 5, CallerExtents = 4, ExtentCount = FirmwareExtents + CallerExtents;

enum class Status { Ok, BadFirmware, BadDigest, BadGeometry, BadIova, Conflict, BadLayout, BadBuffer, Alias };
enum class Region { Invalid, Itcm, Icache, Dtcm, Kernel, KernelExt };
enum class Use { Firmware, Hfi, Log, Vrb, Trace };
enum class Lifetime { Prealloc, Persistent, Caller };

// The caller keeps the full input readable and immutable for each operation.
// Layout retains offsets only. IOVAs enter at full width to detect truncation.
struct Firmware { const uint8_t *data; size_t bytes; };
struct Iovas { uint64_t hfi, log, vrb, trace; };
struct Block {
    uint32_t address, bytes, type, value, payloadOffset;
    Region region;
};
struct Extent {
    uint32_t iova, bytes;
    Region region;
    Use use;
    Lifetime lifetime;
};
struct Layout {
    Block blocks[BlockCount];     // File order. Zero bytes denotes a reservation of value bytes.
    Extent extents[ExtentCount]; // GMU IOVA order, including HFI, log, VRB and trace. No TCM backing.
    uint32_t externalBytes, tcmBytes; // Payload bytes, excluding headers and page padding.
};

inline bool isTcm(Region r) { return r == Region::Itcm || r == Region::Dtcm; }

namespace detail {

inline bool validSpan(const void *p, size_t bytes) {
    return p && bytes && bytes <= UINTPTR_MAX - reinterpret_cast<uintptr_t>(p);
}

inline bool aliases(const void *p, size_t bytes, const void *q, size_t other) {
    const uintptr_t a = reinterpret_cast<uintptr_t>(p), b = reinterpret_cast<uintptr_t>(q);
    return a <= b ? b - a < bytes : a - b < other;
}

inline bool validFirmwareSpan(Firmware fw) {
    return fw.bytes == FirmwareBytes && validSpan(fw.data, fw.bytes);
}

inline bool pinned(Firmware fw) {
    // gmu_gen70900.bin in both 20240716.171840 and 11.0.3.
    static constexpr uint8_t expected[32] = {
        0x96, 0x85, 0xf6, 0x2c, 0x42, 0x54, 0x3b, 0xef, 0xca, 0xee, 0x68, 0xd2, 0x53, 0x55, 0xe1, 0x6b,
        0xf5, 0x5c, 0xdb, 0x0d, 0x57, 0x3b, 0xdd, 0xcc, 0x9f, 0x66, 0x33, 0xf5, 0x9e, 0xec, 0x3f, 0x72
    };
    uint8_t digest[32];
    sha256(fw.data, fw.bytes, digest);
    for (unsigned i = 0; i < sizeof(digest); ++i)
        if (digest[i] != expected[i]) return false;
    return true;
}

inline uint32_t le32(const uint8_t *p) {
    return uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}

inline Region region(uint32_t address, uint32_t bytes) {
    if (!bytes || ((address | bytes) & 3)) return Region::Invalid;
    const uint64_t end = uint64_t(address) + bytes;
    if (end <= 0x4000) return Region::Itcm;
    if (address >= 0x4000 && end <= 0x1000000) return Region::Icache;
    if (address >= 0x10004000 && end <= 0x10008000) return Region::Dtcm;
    if (address >= 0x60000000 && end <= 0x80000000) return Region::Kernel;
    if (address >= 0xc0000000 && end <= 0xe0000000) return Region::KernelExt;
    return Region::Invalid;
}

// A750 has eleven allocation records followed by four data records. Data
// headers contain opaque markers in both metadata fields. Use bytes for size.
inline bool decode(Firmware fw, Layout &work) {
    if (!validSpan(fw.data, fw.bytes) || fw.bytes > FirmwareBytes) return false;
    size_t offset = 0;
    work.tcmBytes = work.externalBytes = 0;
    for (unsigned i = 0; i < BlockCount; ++i) {
        if (fw.bytes - offset < 16) return false;
        const uint8_t *p = fw.data + offset;
        offset += 16;
        Block &b = work.blocks[i];
        b = {le32(p), le32(p + 4), le32(p + 8), le32(p + 12), uint32_t(offset), Region::Invalid};
        if (b.bytes > fw.bytes - offset) return false;
        if (i < MetadataCount) {
            if (b.bytes || (b.type != 1 && b.type != 7)) return false;
        } else if (!b.bytes || b.type != 0xefbeadde || b.value != 0xefbeadde) {
            return false;
        }
        b.region = region(b.address, b.bytes ? b.bytes : b.value);
        if (b.region == Region::Invalid) return false;
        if (!b.bytes) continue;
        for (unsigned j = MetadataCount; j < i; ++j) {
            const Block &prev = work.blocks[j];
            if (prev.address < b.address + b.bytes && b.address < prev.address + prev.bytes) return false;
        }
        if (isTcm(b.region)) work.tcmBytes += b.bytes;
        else work.externalBytes += b.bytes;
        offset += b.bytes;
    }
    return offset == fw.bytes && work.tcmBytes == 540 && work.externalBytes == 77808;
}

// Insertion sort keeps all backing requirements in ascending GMU IOVA order.
inline void insert(Extent *list, unsigned count, Extent e) {
    while (count && list[count - 1].iova > e.iova) {
        list[count] = list[count - 1];
        --count;
    }
    list[count] = e;
}

inline bool reservations(Layout &work) {
    Extent pages[MetadataCount];
    unsigned count = 0;
    for (unsigned i = 0; i < MetadataCount; ++i) {
        const Block &b = work.blocks[i];
        if (isTcm(b.region)) continue;
        const uint32_t mask = PageBytes - 1, start = b.address & ~mask;
        const uint64_t end = (uint64_t(b.address) + b.value + mask) & ~uint64_t(mask);
        if (end > UINT32_MAX || region(start, uint32_t(end - start)) != b.region) return false;
        insert(pages, count++, {start, uint32_t(end - start), b.region, Use::Firmware,
                                b.type == 7 ? Lifetime::Persistent : Lifetime::Prealloc});
    }
    unsigned n = 0;
    for (unsigned i = 0; i < count; ++i) {
        const Extent &e = pages[i];
        if (n) {
            Extent &prev = work.extents[n - 1];
            if (prev.region == e.region && e.iova <= prev.iova + prev.bytes) {
                // Coalesced pages inherit the stronger allocation lifetime.
                if (e.iova + e.bytes > prev.iova + prev.bytes) prev.bytes = e.iova + e.bytes - prev.iova;
                if (e.lifetime == Lifetime::Persistent) prev.lifetime = e.lifetime;
                continue;
            }
        }
        if (n == FirmwareExtents) return false;
        work.extents[n++] = e;
    }
    if (n != FirmwareExtents) return false;
    // Only firmware reservations can cover external data. Check before adding caller ranges.
    for (const Block &b : work.blocks) {
        if (!b.bytes || isTcm(b.region)) continue;
        unsigned j = 0;
        for (; j < n; ++j) {
            const Extent &e = work.extents[j];
            if (b.region == e.region && b.address >= e.iova && b.bytes <= e.bytes &&
                b.address - e.iova <= e.bytes - b.bytes) break;
        }
        if (j == n) return false;
    }
    return true;
}

inline Status place(Iovas io, Layout &work) {
    const struct { uint64_t iova; uint32_t bytes; Use use; } requests[] = {
        {io.hfi, HfiBytes, Use::Hfi}, {io.log, LogBytes, Use::Log},
        {io.vrb, VrbBytes, Use::Vrb}, {io.trace, TraceBytes, Use::Trace}
    };
    static_assert(sizeof(requests) / sizeof(requests[0]) == CallerExtents, "GMU caller reservations");
    unsigned n = FirmwareExtents;
    for (const auto &r : requests) {
        if (r.iova > UINT32_MAX || (r.iova & (PageBytes - 1))) return Status::BadIova;
        const uint32_t start = uint32_t(r.iova);
        const Region area = region(start, r.bytes);
        if (area != Region::Kernel && area != Region::KernelExt) return Status::BadIova;
        insert(work.extents, n++, {start, r.bytes, area, r.use, Lifetime::Caller});
    }
    for (unsigned i = 1; i < n; ++i) {
        const Extent &prev = work.extents[i - 1];
        if (prev.iova + prev.bytes > work.extents[i].iova) return Status::Conflict;
    }
    return Status::Ok;
}

} // namespace detail

// Supply four disjoint 4 KiB aligned GMU IOVAs in Kernel or KernelExt.
// Failure leaves out unchanged. Only consume it on Status::Ok. No allocation,
// physical address, context selection, device I/O or firmware load.
inline Status plan(Firmware fw, Iovas io, Layout &out) {
    if (!detail::validFirmwareSpan(fw)) return Status::BadFirmware;
    if (detail::aliases(&out, sizeof(out), fw.data, fw.bytes)) return Status::Alias;
    if (!detail::pinned(fw)) return Status::BadDigest;
    Layout work = {};
    if (!detail::decode(fw, work) || !detail::reservations(work)) return Status::BadGeometry;
    const Status status = detail::place(io, work);
    if (status == Status::Ok) out = work;
    return status;
}

}} // namespace nx_gpu::gmu
