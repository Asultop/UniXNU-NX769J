// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace nx769j_gpu {
// The hang checker owns the submit lock. The board also excludes HFI
// performance transitions. Only reset a powered and unfenced GX domain.
template<class Io> bool gxAccessible(Io &io)
{
    for (unsigned i = 0; i < 100; ++i) {
        uint32_t control, status, drop;
        if (io.read(0x23b10, &control)) return false;
        if (!control) {
            return !io.read(0x1f8d0, &status) && !(status & 3) &&
                   !io.read(0x23b13, &drop) && !(drop & 3);
        }
        io.delay();
    }
    return false;
}

template<class Io> unsigned restartSteps(Io &io)
{
    if (!gxAccessible(io)) return 1;
    if (!io.halt()) return 2;
    if (!gxAccessible(io)) return 3;
    if (!io.reset()) return 4;
    if (!gxAccessible(io) || !io.configure()) return 5;
    if (!io.restartRing()) return 6;
    if (!io.startCp()) return 7;
    if (!io.restoreMode()) return 8;
    return 0;
}
}
