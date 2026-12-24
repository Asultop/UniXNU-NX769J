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
    assert(frameSource(0x80000002u, 0) == kMdpFrame);
    assert(frameSource(0, 0) == kIntfFrame);
    return 0;
}
