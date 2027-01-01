// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026 zorn port contributors. All rights reserved.
// See LICENSE.zorn. Port of ZornGen7HostRing26::runAuthenticatedBootstrap
// at 87a1a27, used by the Z60U ios26 stack at aa70465.
#pragma once
#include "AdrenoPM4.h"
#include "NativeAdrenoGpuContext.h"
#include "NativeAdrenoRing.h"

namespace nx769j_z60u {
// The board already owns the kernel VM and attached ring. Only the GPU
// writes the two expected values. Keep word zero for the original C10 test.
inline IOReturn checkWritebacks(NativeAdrenoRing &ring, const NativeAdrenoRingClock &clock,
                               const NativeAdrenoRingCache &cache, const NativeAdrenoGpuBuffer &page,
                               volatile uint32_t *scratch, unsigned &matched)
{
    matched = 0;
    if (!scratch || (uintptr_t(scratch) & 3u) || !page.physical ||
        (page.physical & (GpuPageBytes - 1)) || page.bytes != GpuPageBytes ||
        page.iova != GpuScratchIova || !clock.now_us || !cache.publish || !cache.acquire)
        return kIOReturnBadArgument;
    const uint32_t tail = ring.lastSubmitted();
    if (ring.preemption() || !ring.current() || ring.poisoned() ||
        !tail || ring.completedFence() != tail) return kIOReturnNotReady;

    // Keep a single budget across all idle checks, including the mode packet.
    const uint64_t start = clock.now_us(clock.cookie);
    const auto idle = [&]() -> IOReturn {
        constexpr uint32_t budgetUs = 200000;
        const uint64_t elapsed = clock.now_us(clock.cookie) - start;
        if (elapsed >= budgetUs) return kIOReturnTimeout;
        const IOReturn status = ring.idle(&clock, budgetUs - uint32_t(elapsed));
        if (status) return status;
        if (clock.now_us(clock.cookie) - start >= budgetUs) return kIOReturnTimeout;
        uint32_t seen = 0;
        if (ring.readPointer() != ring.writePointer() || ring.fenceValue(&seen) ||
            seen != tail || ring.lastSubmitted() != tail) return kIOReturnIOError;
        return kIOReturnSuccess;
    };
    IOReturn status = idle();
    if (status) return status;
    scratch[1] = 0;
    scratch[2] = 0;
    if (cache.publish(cache.cookie, scratch, GpuPageBytes) || scratch[1] || scratch[2])
        return kIOReturnIOError;
    uint32_t write = 0, wait = 0;
    if (AdrenoPM4Type7(0x3d, 3, &write) != AdrenoPM4Success ||
        AdrenoPM4Type7(0x12, 0, &wait) != AdrenoPM4Success) return kIOReturnBadArgument;
    // Two separate WPTR advances with CP_WAIT_MEM_WRITES. No new timestamp
    // numbers are consumed before Fuxi's existing IRQ and VM probes.
    for (unsigned i = 0; i < 2; ++i) {
        const uint64_t addr = page.iova + 4 * (1 + i);
        const uint32_t expected = 0xc0ffee00u + i;
        const uint32_t packet[] = {write, uint32_t(addr), uint32_t(addr >> 32), expected, wait};
        status = ring.submitUnfenced(packet, 5);
        if (status) return status;
        status = idle();
        if (status) return status;
        if (cache.acquire(cache.cookie, scratch, GpuPageBytes) || scratch[1] != 0xc0ffee00u ||
            scratch[2] != (i ? expected : 0u)) return kIOReturnIOError;
        ++matched;
    }
    return kIOReturnSuccess;
}
}
