// SPDX-License-Identifier: BSD-2-Clause-Patent
// Prepare a private image of the Gen7 GMU address space. No DMA publication.
#pragma once
#include "GmuHwsched.h"

namespace nx_gpu { namespace gmu {
// 104 firmware pages in the pinned 70900 image. The backing is ordinary
// memory. Real IOVAs require an independently owned GMU translation domain.
constexpr size_t FirmwareBacking = 104 * PageBytes;
constexpr size_t StageBytes = FirmwareBacking + HfiBytes + LogBytes + VrbBytes + TraceBytes;

struct Stage {
    Layout layout;
    uint32_t offsets[ExtentCount];
    uint32_t firstRing, lastRing;
};

// Build the CPU image in IOVA order. Firmware source and descriptors must
// remain stable. A failed call must never leave a partially prepared image.
inline Status stage(Firmware fw, uint8_t *storage, size_t capacity, Stage &out) {
    if (!detail::validFirmwareSpan(fw)) return Status::BadFirmware;
    if (!detail::validSpan(storage, capacity) || capacity < StageBytes ||
        (reinterpret_cast<uintptr_t>(storage) & 3)) return Status::BadBuffer;
    if (detail::aliases(storage, capacity, &out, sizeof(out)) ||
        detail::aliases(storage, capacity, fw.data, fw.bytes) ||
        detail::aliases(&out, sizeof(out), fw.data, fw.bytes)) return Status::Alias;
    Stage work = {};
    // A fresh logical address space has only the reservations in the file.
    // Place the caller ranges after the final kernel reservation.
    if (!detail::pinned(fw)) return Status::BadDigest;
    auto &l = work.layout;
    if (!detail::decode(fw, l) || !detail::reservations(l)) return Status::BadGeometry;
    const Extent &last = l.extents[FirmwareExtents - 1];
    if (last.region != Region::Kernel) return Status::BadGeometry;
    const uint64_t base = uint64_t(last.iova) + last.bytes;
    const uint64_t vrbBase = base + HfiBytes + LogBytes;
    const Iovas io = {base, base + HfiBytes, vrbBase, vrbBase + VrbBytes};
    const Status placed = detail::place(io, l);
    if (placed != Status::Ok) return placed;
    size_t used = 0;
    for (unsigned i = 0; i < ExtentCount; ++i) {
        if (l.extents[i].bytes > StageBytes - used) return Status::BadGeometry;
        work.offsets[i] = uint32_t(used);
        used += l.extents[i].bytes;
    }
    if (used != StageBytes || work.offsets[FirmwareExtents] != FirmwareBacking) return Status::BadGeometry;
    auto *hfi = storage + FirmwareBacking;
    auto *vrb = hfi + HfiBytes + LogBytes;
    const Buffers spans = {{io.hfi, hfi, HfiBytes}, {io.log, hfi + HfiBytes, LogBytes},
                           {io.vrb, vrb, VrbBytes}, {io.trace, vrb + VrbBytes, TraceBytes}};
    const Status status = initHwsched(fw, l, spans);
    if (status != Status::Ok) return status;
    // reservations() already checked complete coverage. Leave the TCM
    // payloads in the read-only file until the hardware is held in reset.
    for (size_t i = 0; i < FirmwareBacking; ++i) storage[i] = 0;
    for (const Block &b : l.blocks) {
        if (!b.bytes || isTcm(b.region)) continue;
        for (unsigned i = 0; i < FirmwareExtents; ++i) {
            const Extent &e = l.extents[i];
            if (b.address < e.iova || b.bytes > e.bytes || b.address - e.iova > e.bytes - b.bytes) continue;
            uint8_t *dest = storage + work.offsets[i] + (b.address - e.iova);
            for (size_t j = 0; j < b.bytes; ++j) dest[j] = fw.data[b.payloadOffset + j];
            break;
        }
    }
    work.firstRing = detail::le32(hfi + 4 * (HeaderWords + 1));
    work.lastRing = detail::le32(hfi + 4 * (HeaderWords + 1 + (QueueCount - 1) * QueueWords));
    out = work;
    return Status::Ok;
}
}} // namespace nx_gpu::gmu
