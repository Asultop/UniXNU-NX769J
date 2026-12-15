// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J 70900 cold image. See docs/official-gmu-runtime.md.
#pragma once
#include "GmuTcm.h"
#include "GmuPerf.h"
#include "GmuBandwidth.h"
#include "GmuHfi.h"
#include "GmuFeatures.h"

namespace nx_gpu { namespace gmu {

// Inactive stage 1, lower region only. No ASID, bank, stream route or
// enable bit. The five KGSL words are inputs to a future stopped-GMU loader.
struct Runtime {
    uint64_t ttbr0Base;
    uint32_t tcr, tcr2, mair0;
    struct Word { uint32_t kgslWord, value; } queueTable, queueInfo, vrb, core, log;
    // CPU-only templates outside all GMU mappings. No sequence allocated.
    perf::Table performance;
    bandwidth::Table bus;
    dcvs::Command lowest;
    features::Acd acd;
    enum Packet : unsigned { Performance, Bandwidth, CoreStart, Dcvs, AcdTable, Packets };
    uint32_t headers[Packets];

    static bool control(features::Request feature, features::Phase phase, bool lpac,
                        uint32_t (&ring)[hfi::Capacity], hfi::Cursor &pos, unsigned sequence, uint32_t &request) {
        return features::allowed(feature, phase, lpac) &&
               hfi::enqueuePrivate(ring, pos, features::Controls[feature], 4, sequence, request);
    }

    // These are independent packets. LPAC follows preemption. DCVS belongs
    // to a running GMU. Never enqueue at bind.
    bool command(Packet packet, uint32_t (&ring)[hfi::Capacity], hfi::Cursor &pos,
                 unsigned sequence, uint32_t &request) const {
        const uint32_t start[] = {0x0e, 0};
        const uint32_t vote[] = {lowest.header, lowest.ack, lowest.performance, lowest.bandwidth};
        const uint32_t *data;
        unsigned count;
        switch (packet) {
        case Performance: data = performance.words; count = perf::Words; break;
        case Bandwidth: data = bus.words; count = bandwidth::Words; break;
        case CoreStart: data = start; count = 2; break;
        case Dcvs: data = vote; count = 4; break;
        case AcdTable: data = acd.words; count = features::AcdWords; break;
        default: return false;
        }
        uint32_t check;
        return hfi::prepare(pos, data[0], count, 0, check) && check == headers[packet] &&
               hfi::enqueuePrivate(ring, pos, data, count, sequence, request);
    }
};

// Keep the frame lists, CPU addresses, staged bytes and binding together.
// The allocation is wired, page-aligned and never moved or copied while held.
struct PrivateImage {
    uint8_t backing[StageBytes];
    uint64_t words[TableBytes / sizeof(uint64_t)];
    uint64_t pages[BackingPages], tables[TablePages];
    Stage staged;
    TcmStage tcm;
    Runtime runtime;

    TableFrames frames() const { return {pages, BackingPages, tables, TablePages, 36}; }
};
static_assert(__builtin_offsetof(PrivateImage, words) == StageBytes, "page aligned tables");

namespace detail {

// tableStage() has already checked every file offset, extent, size and role.
// Compare both destinations with the same immutable file used by stage().
inline Status coldPayloads(Firmware fw, const PrivateImage &image) {
    const Block *blocks = image.staged.layout.blocks;
    const Block &code = blocks[12];
    for (unsigned i = 0; i < code.bytes; ++i)
        if (image.backing[i] != fw.data[code.payloadOffset + i]) return Status::BadDigest;
    // Independent stock transfer order. Never index either byte span with
    // a retained offset before verifying the transfer against the file.
    constexpr unsigned indices[] = {11, 13, 14};
    constexpr uint32_t kgslWords[] = {0x1b400, 0x1d3e6, 0x1d3f7};
    static_assert(TcmTransfers == 3, "70900 TCM transfers");
    unsigned used = 0;
    for (unsigned i = 0; i < TcmTransfers; ++i) {
        const TcmTransfer &t = image.tcm.transfers[i];
        const Block &b = blocks[indices[i]];
        if (t.block != indices[i] || t.kgslWord != kgslWords[i] || t.dataOffset != used ||
            t.wordCount != b.bytes / 4 || b.bytes > TcmBytes - used) return Status::BadLayout;
        for (unsigned j = 0; j < b.bytes; ++j)
            if (image.tcm.data[used++] != fw.data[b.payloadOffset + j]) return Status::BadDigest;
    }
    return used == TcmBytes ? Status::Ok : Status::BadLayout;
}

template<size_t N>
inline bool matchesHeader(const uint8_t *data, const uint32_t (&words)[N]) {
    for (unsigned i = 0; i < N; ++i) if (le32(data + 4 * i) != words[i]) return false;
    return true;
}

inline bool coldPointers(const PrivateImage &image, const Extent *caller) {
    const uint32_t *offset = image.staged.offsets + FirmwareExtents;
    const auto *hfi = image.backing + offset[0];
    const auto headers = coldHeaders(caller[3].iova);
    if (!matchesHeader(image.backing + offset[2], headers.vrb) ||
        !matchesHeader(image.backing + offset[3], headers.trace) || !matchesHeader(hfi, headers.hfi))
        return false;
    for (unsigned q = 0; q < QueueCount; ++q) {
        const auto *p = hfi + 4 * (HeaderWords + q * QueueWords);
        if (le32(p) != 1 || le32(p + 4) != caller[0].iova + RingOffset + q * RingBytes ||
            le32(p + 8) != (q | (priority(q) << 8)) || le32(p + 12) != RingWords) return false;
        // No commands, notifications or previous producer/consumer state.
        for (unsigned i = 4; i < QueueWords; ++i) if (le32(p + 4 * i)) return false;
    }
    for (unsigned i = 0; i < QueueCount * RingBytes; i += 4)
        if (le32(hfi + RingOffset + i)) return false;
    return true;
}

// Recompute into a separate output so a delayed handoff cannot silently
// repair a corrupted binding. The caller retains the original allocation.
template<class Translate>
inline Status deriveRuntime(Firmware fw, const PrivateImage &image, Translate translate, Runtime &out) {
    if (!detail::validFirmwareSpan(fw)) return Status::BadFirmware;
    if (detail::aliases(&image, sizeof(image), fw.data, fw.bytes)) return Status::Alias;
    if (reinterpret_cast<uintptr_t>(&image) & (PageBytes - 1)) return Status::BadBuffer;
    const auto status = auditTables(image.staged, image.frames(), image.words, TableBytes);
    if (status != Status::Ok) return status;
    // The pinned stage has HFI, log, VRB and trace in that order. The
    // general plan() API also supports other orders outside this cold path.
    const Extent *caller = image.staged.layout.extents + FirmwareExtents;
    if (!detail::coldPointers(image, caller)) return Status::BadLayout;
    if (!detail::pinned(fw)) return Status::BadDigest;
    const Status payloads = detail::coldPayloads(fw, image);
    if (payloads != Status::Ok) return payloads;

    // No parent descriptor describes the L1 page. Even an otherwise perfect
    // walk can accept a stale, unique tables[0]. Check all 4K frames again.
    for (size_t i = 0; i < BackingPages; ++i)
        if (translate(image.backing + i * PageBytes) != image.pages[i]) return Status::BadBuffer;
    for (size_t i = 0; i < TablePages; ++i)
        if (translate(image.words + i * detail::Entries) != image.tables[i]) return Status::BadBuffer;

    // ArmSmmu4K lower-only 4K profile. T0SZ=25, outer-shareable NC walk,
    // EPD1, TG1=4K. TCR2.PASIZE=1 for 36 bits. No ASID is implied.
    static_assert(TableInputBits == 39 && LogBytes == 16 * PageBytes, "70900 runtime profile");
    Runtime work = {image.tables[0], 0x80802000u | (64 - TableInputBits), 0x38011, uint32_t(TableMair),
           {0x1f985, caller[0].iova}, {0x1f984, 1}, {0x1f9d0, caller[2].iova},
           {0x1f9cf, 0x70901u << 8}, {0x1f9cd, caller[1].iova | (caller[1].bytes / PageBytes - 1)}, {}, {}, {}, {}, {}};
    // The fifth version word ends the last authenticated DTCM block.
    const uint32_t version = le32(image.tcm.data + TcmBytes - 4);
    constexpr auto gfx = perf::rail(perf::Graphics), system = perf::rail(perf::System);
    if (!perf::build(version, gfx, system, system, work.performance) ||
        !dcvs::inspect(gfx.levels, gfx.count, work.lowest)) return Status::BadLayout;
    bandwidth::build(work.bus);
    if (!features::build(features::Levels, work.acd)) return Status::BadLayout;
    auto *headers = work.headers;
    if (!hfi::prepare({}, work.performance.words[0], perf::Words, 0, headers[Runtime::Performance]) ||
        !hfi::prepare({}, work.bus.words[0], bandwidth::Words, 0, headers[Runtime::Bandwidth]) ||
        !hfi::prepare({}, work.acd.words[0], features::AcdWords, 0, headers[Runtime::AcdTable]) ||
        !hfi::prepare({}, 0x0e, 2, 0, headers[Runtime::CoreStart]) ||
        !hfi::prepare({}, work.lowest.header, 4, 0, headers[Runtime::Dcvs])) return Status::BadLayout;
    out = work;
    return Status::Ok;
}

} // namespace detail

// Use after stage(), stageTcm() and buildTables(), before cleanImage().
// translate must look up the live CPU mapping independently of the saved PAs.
// Only a successful call supplies a binding. No MMIO or DMA publication.
template<class Translate>
inline Status bindRuntime(Firmware fw, PrivateImage &image, Translate translate) {
    return detail::deriveRuntime(fw, image, translate, image.runtime);
}

// Recheck all 149 translations and both payload destinations after waiting
// for CX. Include the boot words without comparing structure padding.
template<class Translate>
inline bool verifyRuntime(Firmware fw, const PrivateImage &image, Translate translate) {
    Runtime expected;
    if (detail::deriveRuntime(fw, image, translate, expected) != Status::Ok) return false;
    const Runtime &r = image.runtime;
    for (unsigned i = 0; i < Runtime::Packets; ++i)
        if (r.headers[i] != expected.headers[i]) return false;
    for (unsigned i = 0; i < perf::Words; ++i)
        if (r.performance.words[i] != expected.performance.words[i]) return false;
    for (unsigned i = 0; i < bandwidth::Words; ++i)
        if (r.bus.words[i] != expected.bus.words[i]) return false;
    for (unsigned i = 0; i < features::AcdWords; ++i)
        if (r.acd.words[i] != expected.acd.words[i]) return false;
    if (r.lowest.header != expected.lowest.header || r.lowest.ack != expected.lowest.ack ||
        r.lowest.performance != expected.lowest.performance || r.lowest.bandwidth != expected.lowest.bandwidth)
        return false;
    auto same = [](Runtime::Word a, Runtime::Word b) {
        return a.kgslWord == b.kgslWord && a.value == b.value;
    };
    return r.ttbr0Base == expected.ttbr0Base && r.tcr == expected.tcr &&
           r.tcr2 == expected.tcr2 && r.mair0 == expected.mair0 &&
           same(r.queueTable, expected.queueTable) && same(r.queueInfo, expected.queueInfo) &&
           same(r.vrb, expected.vrb) && same(r.core, expected.core) && same(r.log, expected.log);
}

}} // namespace nx_gpu::gmu
