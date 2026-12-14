// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J 70900 cold image. See docs/official-gmu-runtime.md.
#pragma once
#include "GmuTcm.h"

namespace nx_gpu { namespace gmu {

// Inactive stage 1, lower region only. No ASID, bank, stream route or
// enable bit. The five KGSL words are inputs to a future stopped-GMU loader.
struct Runtime {
    uint64_t ttbr0Base;
    uint32_t tcr, tcr2, mair0;
    struct Word { uint32_t kgslWord, value; } queueTable, queueInfo, vrb, core, log;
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
    out = {image.tables[0], 0x80802000u | (64 - TableInputBits), 0x38011, uint32_t(TableMair),
           {0x1f985, caller[0].iova}, {0x1f984, 1}, {0x1f9d0, caller[2].iova},
           {0x1f9cf, 0x70901u << 8}, {0x1f9cd, caller[1].iova | (caller[1].bytes / PageBytes - 1)}};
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
    auto same = [](Runtime::Word a, Runtime::Word b) {
        return a.kgslWord == b.kgslWord && a.value == b.value;
    };
    return r.ttbr0Base == expected.ttbr0Base && r.tcr == expected.tcr &&
           r.tcr2 == expected.tcr2 && r.mair0 == expected.mair0 &&
           same(r.queueTable, expected.queueTable) && same(r.queueInfo, expected.queueInfo) &&
           same(r.vrb, expected.vrb) && same(r.core, expected.core) && same(r.log, expected.log);
}

}} // namespace nx_gpu::gmu
