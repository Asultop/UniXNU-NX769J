// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J A750. See docs/official-gmu-tcm.md for the stock KGSL word bases.
#pragma once
#include "GmuTables.h"

namespace nx_gpu { namespace gmu {

constexpr unsigned TcmTransfers = 3, TcmBytes = 540;

struct TcmTransfer {
    uint32_t block;       // Index in Stage::layout.blocks, preserving file order.
    uint32_t kgslWord;    // Word index relative to the GPU register base.
    uint32_t dataOffset;  // Byte offset in TcmStage::data.
    uint32_t wordCount;
};

struct TcmStage {
    TcmTransfer transfers[TcmTransfers];
    uint8_t data[TcmBytes]; // Little-endian payloads only. Gaps have no transfer.
};

// Use the same immutable firmware and successful stage() result. The caller
// supplies disjoint ordinary RAM. No register access or page table entries.
// Only the packed TCM bytes get a second digest. Failure leaves out untouched.
inline Status stageTcm(Firmware fw, const Stage &staged, TcmStage &out) {
    if (!detail::validFirmwareSpan(fw)) return Status::BadFirmware;
    if (detail::aliases(&out, sizeof(out), fw.data, fw.bytes) ||
        detail::aliases(&out, sizeof(out), &staged, sizeof(staged)) ||
        detail::aliases(&staged, sizeof(staged), fw.data, fw.bytes)) return Status::Alias;
    // Reuse the table walker's exact block, source span and region checks.
    if (!detail::tableStage(staged)) return Status::BadLayout;

    TcmStage work = {};
    unsigned count = 0, used = 0;
    for (unsigned i = MetadataCount; i < BlockCount; ++i) {
        const Block &b = staged.layout.blocks[i];
        if (!isTcm(b.region)) continue;
        if (count == TcmTransfers || b.bytes > TcmBytes - used) return Status::BadGeometry;
        const bool itcm = b.region == Region::Itcm;
        const uint32_t offset = b.address - (itcm ? 0u : 0x10004000u);
        const uint32_t word = (itcm ? 0x1b400u : 0x1c400u) + offset / 4;
        work.transfers[count++] = {i, word, used, b.bytes / 4};
        for (unsigned j = 0; j < b.bytes; ++j) work.data[used++] = fw.data[b.payloadOffset + j];
    }
    if (count != TcmTransfers || used != TcmBytes) return Status::BadGeometry;

    // SHA-256 of the three payloads concatenated in KGSL load order.
    static constexpr uint8_t expected[32] = {
        0x21, 0x29, 0xdc, 0x1b, 0xf6, 0x57, 0x69, 0x23, 0xfc, 0x41, 0x44, 0xe5, 0x09, 0x86, 0x40, 0xe0,
        0x17, 0xe5, 0x5d, 0xf5, 0x69, 0x9e, 0xe8, 0x2f, 0xc5, 0x23, 0x5d, 0x5e, 0x4c, 0x65, 0xff, 0x47
    };
    uint8_t digest[32];
    detail::sha256(work.data, used, digest);
    for (unsigned i = 0; i < sizeof(digest); ++i)
        if (digest[i] != expected[i]) return Status::BadDigest;
    out = work;
    return Status::Ok;
}

}} // namespace nx_gpu::gmu
