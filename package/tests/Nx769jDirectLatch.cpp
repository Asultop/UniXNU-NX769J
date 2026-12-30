// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../display/Nx769jDirectLatch.h"
#include <cassert>
#include <cstdint>
#include <map>

int main()
{
    using namespace nx769j_direct_latch;
    std::map<uint32_t, uint32_t> regs = {
        {kAutoRefresh, 0x80000001u},
        {kIntfConfig, 0},
        {kMdpFrame, 40},
        {kIntfFrame, 7},
        {kFlush, 0},
        {kVig0 + 0x14, kSplash},
        {kVig1 + 0x14, kSplash},
        {kVig0 + 0x24, kStride},
        {kVig1 + 0x24, kStride},
    };
    auto read = [&](uint32_t offset) { return regs[offset]; };
    auto write = [&](uint32_t offset, uint32_t value) { regs[offset] = value; };
    assert(splashReady(read));
    regs[kVig1 + 0x24] = kStride + 4;
    assert(!splashReady(read));
    regs[kVig1 + 0x24] = kStride;
    regs[kFlush] = kPipeMask;
    assert(!splashReady(read));
    regs[kFlush] = 0;
    unsigned waits = 0;
    auto wait = [&](unsigned) {
        ++waits;
        if (waits == 2) {
            regs[kVig0 + 0x14] = regs[kVig1 + 0x14] = kSlot0;
            regs[kFlush] = 0;
            regs[kMdpFrame] = 41;
        }
    };
    uint32_t frame = 0;
    assert(flipAndConfirm(read, write, wait, kSlot0, &frame));
    assert(frame == 41);
    assert(regs[kVig0 + 0x14] == kSlot0 && regs[kVig1 + 0x14] == kSlot0);

    waits = 0;
    auto restore = [&](unsigned) {
        ++waits;
        if (waits == 1) {
            regs[kVig0 + 0x14] = regs[kVig1 + 0x14] = kSplash;
            regs[kFlush] = 0;
            regs[kMdpFrame] = 42;
        }
    };
    assert(flipAndConfirm(read, write, restore, kSplash, &frame));
    assert(frame == 42);

    waits = 0;
    auto stuck = [&](unsigned) { ++waits; };
    regs[kMdpFrame] = 50;
    regs[kFlush] = kPipeMask;
    assert(!flipAndConfirm(read, write, stuck, kSlot0, &frame));
    assert(waits == 500);
    // A tick between posting the addresses and publishing FLUSH is not
    // evidence of a flip. Both address registers can return shadow values.
    frame = 0;
    regs[kFlush] = 0;
    auto crossedPost = [&](unsigned address, unsigned value) {
        if (address == kFlush) ++regs[kMdpFrame];
        regs[address] = value;
    };
    auto clear = [&](unsigned) { regs[kFlush] = 0; };
    assert(!flipAndConfirm(read, crossedPost, clear, kSlot0, &frame));
    assert(!frame);

    // A counter switch is a new epoch. No second edge means no retirement.
    regs[kIntfFrame] = 800;
    auto switchSource = [&](unsigned) {
        regs[kAutoRefresh] = 0;
        regs[kFlush] = 0;
        ++regs[kMdpFrame];
    };
    assert(!flipAndConfirm(read, write, switchSource, kSplash, &frame));
    waits = 0;
    auto advanceNew = [&](unsigned) {
        ++waits;
        regs[kFlush] = 0;
        regs[kAutoRefresh] = 0x80000000u;
        if (waits == 3) ++regs[kMdpFrame];
    };
    assert(flipAndConfirm(read, write, advanceNew, kSlot0, &frame));
    assert(waits == 3 && frame == regs[kMdpFrame]);

    // Inconsistent address, pitch, FLUSH, source or frame during a sample.
    for (unsigned bad : {kVig0+0x14, kVig1+0x14, kVig0+0x24, kVig1+0x24,
                         kFlush, kMdpFrame, kAutoRefresh}) {
        unsigned seen = 0;
        bool sampling = false;
        auto torn = [&](unsigned address) {
            uint32_t value = read(address);
            if (sampling && address == bad && ++seen % 2 == 0) {
                if (bad == kFlush) return kPipeMask;
                if (bad == kAutoRefresh) return 0u;
                return uint32_t(value + 1);
            }
            return value;
        };
        auto edge = [&](unsigned) {
            ++regs[kMdpFrame];
            regs[kFlush] = 0;
            sampling = true;
            seen = 0;
        };
        assert(!flipAndConfirm(torn, write, edge, kSplash, &frame));
    }
    assert(advanced(UINT32_MAX - 2, 1) && !advanced(10, 9));
    assert(!advanced(UINT32_MAX, 1) && !advanced(5, UINT32_MAX));
    Observation late;
    assert(!flipAndConfirm(read, write, stuck, kSplash, &frame, &late));
    assert(late.posted && !late.confirm(read, kSplash, &frame));
    regs[kFlush] = 0;
    assert(!late.confirm(read, kSplash, &frame));
    ++regs[kMdpFrame];
    assert(late.confirm(read, kSplash, &frame));
    regs[kAutoRefresh] = UINT32_MAX;
    assert(!flipAndConfirm(read, write, stuck, kSlot0, &frame, &late));
    assert(!late.posted && !late.confirm(read, kSlot0, &frame));
    regs[kAutoRefresh] = 0x80000000u;
    regs[kFlush] = kPipeMask;
    regs[kVig0 + 0x14] = regs[kVig1 + 0x14] = kSlot0;
    unsigned writes = 0;
    auto countWrite = [&](unsigned address, unsigned value) {
        ++writes;
        write(address, value);
    };
    assert(!flipAndConfirm(read, countWrite, stuck, kSplash, &frame, &late));
    assert(!late.posted && !writes);
    // An edge while the preceding request was busy must not count.
    ++regs[kMdpFrame];
    regs[kFlush] = 0;
    assert(postWhenIdle(read, countWrite, kSplash, late));
    assert(writes == 3 && late.posted);
    regs[kFlush] = 0;
    assert(!postWhenIdle(read, countWrite, kSplash, late));
    assert(writes == 3 && !late.confirm(read, kSplash, &frame));
    ++regs[kMdpFrame];
    assert(late.confirm(read, kSplash, &frame));
    assert(frameSource(0x80000002u, 0) == kMdpFrame);
    assert(frameSource(0, 0) == kIntfFrame);
    return 0;
}
