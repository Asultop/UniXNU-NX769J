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

template<class Read>
bool paired(Read read, uint32_t iova)
{
    if (read(kFlush) & kPipeMask) return false;
    for (unsigned i = 0; i < 2; ++i) {
        if (read(kVig0 + 0x14) != iova || read(kVig1 + 0x14) != iova ||
            read(kVig0 + 0x24) != kStride || read(kVig1 + 0x24) != kStride) return false;
    }
    return !(read(kFlush) & kPipeMask);
}

template<class Read>
bool pageReady(Read read, uint32_t page)
{
    const auto source = frameSource(read(kAutoRefresh), read(kIntfConfig));
    if (!source) return false;
    const auto first = read(source);
    return first != UINT32_MAX && paired(read, page) &&
        frameSource(read(kAutoRefresh), read(kIntfConfig)) == source && read(source) == first;
}

template<class Read>
bool splashReady(Read read)
{
    return pageReady(read, kSplash);
}

// A flush may cross a display edge. Arm the baseline after posting, then
// require the same counter to bracket both VIG samples and both flush reads.
struct Observation {
    uint32_t source = 0;
    uint32_t baseline = UINT32_MAX;
    bool posted = false;

    template<class Read>
    void arm(Read read) {
        source = frameSource(read(kAutoRefresh), read(kIntfConfig));
        baseline = source ? read(source) : UINT32_MAX;
        posted = true;
    }

    template<class Read>
    bool confirm(Read read, uint32_t iova, uint32_t *frameOut) {
        if (!posted || !iova) return false;
        const uint32_t active = frameSource(read(kAutoRefresh), read(kIntfConfig));
        const uint32_t frame = active ? read(active) : UINT32_MAX;
        if (active != source || frame == UINT32_MAX || baseline == UINT32_MAX) {
            source = active;
            baseline = frame;
            return false;
        }
        if (!advanced(baseline, frame) || !paired(read, iova)) return false;
        if (frameSource(read(kAutoRefresh), read(kIntfConfig)) != active ||
            read(active) != frame) {
            source = 0;
            baseline = UINT32_MAX;
            return false;
        }
        if (frameOut) *frameOut = frame;
        return true;
    }
};

template<class Read, class Write>
bool postWhenIdle(Read read, Write write, uint32_t iova, Observation &proof)
{
    if (proof.posted || (iova != kSplash && iova != kSlot0)) return false;
    if (iova == kSlot0 && !splashReady(read)) return false;
    if (read(kFlush) & kPipeMask) return false;
    write(kVig0 + 0x14, iova);
    write(kVig1 + 0x14, iova);
    write(kFlush, kPipeMask);
    proof.arm(read);
    return true;
}

template<class Read, class Write, class Wait>
bool flipAndConfirm(Read read, Write write, Wait wait, uint32_t iova, uint32_t *frameOut,
                    Observation *pending = nullptr)
{
    Observation local;
    auto &proof = pending ? *pending : local;
    proof = {};
    if (iova != kSplash && iova != kSlot0) return false;
    for (unsigned i = 0; i < 500; ++i) {
        if (!proof.posted) postWhenIdle(read, write, iova, proof);
        wait(100);
        if (proof.confirm(read, iova, frameOut)) return true;
    }
    return false;
}
}
