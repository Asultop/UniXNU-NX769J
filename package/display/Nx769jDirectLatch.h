// SPDX-License-Identifier: BSD-2-Clause-Patent
// One paired Magic9 flip. The caller owns the MDSS mapping and the restore.
#pragma once
#include <stdint.h>

namespace nx769j_direct_latch {
constexpr uint32_t kVig0 = 0x5000;
constexpr uint32_t kVig1 = 0x7000;
constexpr uint32_t kFlush = 0x16018;
constexpr uint32_t kIntfConfig = 0x36004;
constexpr uint32_t kMdpFrame = 0x360a4;
constexpr uint32_t kIntfFrame = 0x360ac;
constexpr uint32_t kAutoRefresh = 0x362b4;
constexpr uint32_t kSplash = 0xe3940000u;
constexpr uint32_t kSlot0 = 0xe43d0000u;
constexpr uint32_t kStride = 4464;
constexpr uint32_t kPipeMask = 3;
constexpr uint32_t kMdssBytes = 0x84000;

inline uint32_t frameSource(uint32_t automatic, uint32_t config)
{
    if (automatic == UINT32_MAX || config == UINT32_MAX) return 0;
    return ((automatic | config) & 0x80000000u) ? kMdpFrame : kIntfFrame;
}

inline bool advanced(uint32_t before, uint32_t current)
{
    const uint32_t delta = current - before;
    return before != UINT32_MAX && current != UINT32_MAX && delta && delta < 0x80000000u;
}

template<class Read, class Write, class Wait>
bool flipAndConfirm(Read read, Write write, Wait wait, uint32_t iova, uint32_t *frameOut)
{
    const uint32_t source = frameSource(read(kAutoRefresh), read(kIntfConfig));
    if (!source || !iova) return false;
    const uint32_t before = read(source);
    write(kVig0 + 0x14, iova);
    write(kVig1 + 0x14, iova);
    write(kFlush, kPipeMask);
    for (unsigned i = 0; i < 500; ++i) {
        wait(100);
        const uint32_t flush = read(kFlush);
        const uint32_t left = read(kVig0 + 0x14);
        const uint32_t right = read(kVig1 + 0x14);
        const uint32_t pitch0 = read(kVig0 + 0x24);
        const uint32_t pitch1 = read(kVig1 + 0x24);
        const uint32_t frame = read(source);
        if (!(flush & kPipeMask) && left == iova && right == iova &&
            pitch0 == kStride && pitch1 == kStride && advanced(before, frame)) {
            if (frameOut) *frameOut = frame;
            return true;
        }
    }
    return false;
}
}
