// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026, UniXNU contributors. All rights reserved.
// Adapted from vendor/Ace5Gmu/giulia_gpu_hfi.h in UniXNU-houji-lonzzi
// 99beb109d66d24d3a1780901cb8958ec3fb24b06. Full notice in GmuLayout.h.
#pragma once
#include "GmuLayout.h"

namespace nx_gpu { namespace gmu {

constexpr uint32_t QueueCount = 17, HeaderWords = 6, QueueWords = 12;
constexpr uint32_t TableWords = HeaderWords + QueueCount * QueueWords;
constexpr uint32_t RingOffset = (TableWords * 4 + 15) & ~15u;
constexpr uint32_t RingWords = 1024, RingBytes = RingWords * 4;
static_assert(TableWords == 210 && RingOffset == 0x350, "Gen7 HWSCHED table");
static_assert(RingOffset + QueueCount * RingBytes == 0x11350 && HfiBytes >= 0x11358,
              "HWSCHED rings and stock allocation request must fit");

// The IOVA belongs to this buffer in the caller's GMU address space.
// bytes is CPU capacity. Only the logical size of each buffer is cleared.
struct Buffer { uint64_t iova; void *data; size_t bytes; };
struct Buffers { Buffer hfi, log, vrb, trace; };

namespace detail {

inline bool sameLayout(const Layout &a, const Layout &b) {
    if (a.externalBytes != b.externalBytes || a.tcmBytes != b.tcmBytes) return false;
    for (unsigned i = 0; i < BlockCount; ++i) {
        const Block &x = a.blocks[i], &y = b.blocks[i];
        if (x.address != y.address || x.bytes != y.bytes || x.type != y.type || x.value != y.value ||
            x.payloadOffset != y.payloadOffset || x.region != y.region) return false;
    }
    for (unsigned i = 0; i < ExtentCount; ++i) {
        const Extent &x = a.extents[i], &y = b.extents[i];
        if (x.iova != y.iova || x.bytes != y.bytes || x.region != y.region ||
            x.use != y.use || x.lifetime != y.lifetime) return false;
    }
    return true;
}

inline uint32_t priority(unsigned q) {
    return q < 7 ? 0 : q < 11 ? 1 : q < 14 ? 2 : q < 16 ? 3 : 4;
}

// KGSL first_open and gmu_core_trace_header_init. VRB length is in words.
// The trace header uses bytes and a zero-extended self IOVA. The rest of
// each allocation starts at zero. See docs/official-gmu-runtime.md.
struct ColdHeaders {
    uint32_t vrb[3], trace[12], hfi[HeaderWords];
};

inline ColdHeaders coldHeaders(uint32_t trace) {
    return {{VrbBytes / 4, 0, trace},
            {0, 0x40000001, 0x50, TraceBytes, 0, 0, 0, 0, trace, 0, 5, 1},
            {0, TableWords, HeaderWords, QueueWords, QueueCount, QueueCount}};
}

// Write the little-endian wire format into raw byte storage.
inline void putWord(uint8_t *table, unsigned word, uint32_t value) {
    for (unsigned i = 0; i < 4; ++i) table[4 * word + i] = uint8_t(value >> (8 * i));
}

template<size_t N>
inline void putHeader(void *data, const uint32_t (&words)[N]) {
    for (unsigned i = 0; i < N; ++i) putWord(static_cast<uint8_t *>(data), i, words[i]);
}

} // namespace detail

// Only for exclusive, inactive ordinary RAM. Keep fw and the descriptors
// immutable. Supply disjoint, 4-byte aligned writable spans without alternate
// aliases. The driver owns mapping attributes (Normal NC for shared queues)
// and publication. Only CPU address ranges and logical GMU IOVAs are checked.
// Failure leaves all buffers untouched. Success prepares the cold headers and empty queues.
inline Status initHwsched(const Firmware &fw, const Layout &layout, const Buffers &buffers) {
    if (!detail::validFirmwareSpan(fw)) return Status::BadFirmware;
    const Buffer *const spans[] = {&buffers.hfi, &buffers.log, &buffers.vrb, &buffers.trace};
    constexpr size_t sizes[] = {HfiBytes, LogBytes, VrbBytes, TraceBytes};
    static_assert(sizeof(spans) / sizeof(spans[0]) == CallerExtents &&
                  sizeof(sizes) / sizeof(sizes[0]) == CallerExtents, "GMU caller spans");
    for (unsigned i = 0; i < CallerExtents; ++i) {
        const Buffer &s = *spans[i];
        if (s.bytes < sizes[i] || !detail::validSpan(s.data, s.bytes) ||
            (reinterpret_cast<uintptr_t>(s.data) & 3)) return Status::BadBuffer;
        if (detail::aliases(s.data, s.bytes, &buffers, sizeof(buffers)) ||
            detail::aliases(s.data, s.bytes, &layout, sizeof(layout)) ||
            detail::aliases(s.data, s.bytes, &fw, sizeof(fw)) ||
            detail::aliases(s.data, s.bytes, fw.data, fw.bytes)) return Status::Alias;
        for (unsigned j = 0; j < i; ++j)
            if (detail::aliases(s.data, s.bytes, spans[j]->data, spans[j]->bytes)) return Status::Alias;
    }
    // Recheck the actual bytes and placements before trusting a retained plan.
    Layout verified;
    const Iovas io = {buffers.hfi.iova, buffers.log.iova, buffers.vrb.iova, buffers.trace.iova};
    const Status status = plan(fw, io, verified);
    if (status != Status::Ok) return status;
    if (!detail::sameLayout(verified, layout)) return Status::BadLayout;

    for (unsigned i = 0; i < CallerExtents; ++i) {
        auto *data = static_cast<uint8_t *>(spans[i]->data);
        for (size_t j = 0; j < sizes[i]; ++j) data[j] = 0;
    }
    const auto headers = detail::coldHeaders(uint32_t(io.trace));
    detail::putHeader(buffers.vrb.data, headers.vrb);
    detail::putHeader(buffers.trace.data, headers.trace);
    auto *table = static_cast<uint8_t *>(buffers.hfi.data);
    detail::putHeader(table, headers.hfi);
    for (unsigned q = 0; q < QueueCount; ++q) {
        const unsigned header = HeaderWords + q * QueueWords;
        detail::putWord(table, header, 1);
        detail::putWord(table, header + 1, uint32_t(buffers.hfi.iova) + RingOffset + q * RingBytes);
        detail::putWord(table, header + 2, q | (detail::priority(q) << 8));
        detail::putWord(table, header + 3, RingWords);
    }
    return Status::Ok;
}

}} // namespace nx_gpu::gmu
