// SPDX-License-Identifier: BSD-2-Clause-Patent
// CPU-to-device cache maintenance for the private NX769J GMU image.
#pragma once
#include "GmuTables.h"

namespace nx_gpu { namespace gmu {

// Call after auditTables() with the same exclusively owned, stable buffers.
// The caller supplies the CPU line size in bytes and runs both callbacks on
// the same core. No callback runs on rejection. Capacity tails stay untouched.
template<class Clean, class Barrier>
inline bool cleanImage(const void *backing, size_t backingBytes, const void *tables, size_t tableBytes,
                       unsigned line, Clean clean, Barrier barrier) {
    const uintptr_t data = reinterpret_cast<uintptr_t>(backing);
    const uintptr_t pt = reinterpret_cast<uintptr_t>(tables);
    // Use the board framebuffer's line-size bounds. A divisor of 4 KiB is a power of two.
    if (line < 16 || line > 2048 || PageBytes % line != 0) return false;
    if (backingBytes < StageBytes || tableBytes < TableBytes ||
        !detail::validSpan(backing, backingBytes) || !detail::validSpan(tables, tableBytes) ||
        ((data | pt) & (PageBytes - 1)) ||
        detail::aliases(backing, backingBytes, tables, tableBytes)) return false;

    barrier();
    for (size_t offset = 0; offset < StageBytes; offset += line) clean(data + offset);
    barrier();
    for (size_t offset = 0; offset < TableBytes; offset += line) clean(pt + offset);
    barrier();
    return true;
}

}} // namespace nx_gpu::gmu
