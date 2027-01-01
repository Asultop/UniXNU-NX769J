// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

// Shared by NativeRamBlock and the post-start media check. This policy
// applies to volatile DBRDISK1 volumes only, never to physical UFS.
namespace nx_sparse_data {
constexpr uint64_t residentLimit = 4ULL << 30;
constexpr bool accepts(uint64_t bytes) {
    return bytes && !(bytes & 4095) &&
        (bytes <= (4ULL << 30) || bytes == (16ULL << 30));
}
static_assert(accepts(3ULL << 30) && accepts(4ULL << 30) && accepts(16ULL << 30),
              "supported sparse Data geometry");
static_assert(!accepts(0) && !accepts(1) && !accepts(5ULL << 30) &&
              !accepts((16ULL << 30) + 4096), "invalid sparse Data geometry");
}
