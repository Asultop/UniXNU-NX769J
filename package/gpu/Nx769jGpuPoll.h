// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

namespace nx769j_gpu {
// Only for a known pending fence outside the submission lock. Zero keeps
// the original idle callback, including every short caller budget.
inline unsigned pendingPauseUs(uint64_t elapsed, uint64_t budget, uint64_t checkAt)
{
    if (budget <= 1000 || elapsed < 500 || elapsed >= budget || elapsed >= checkAt) return 0;
    const uint64_t remaining = (budget < checkAt ? budget : checkAt) - elapsed;
    const unsigned desired = elapsed < 1000 ? 40 : 80;
    return remaining < desired ? unsigned(remaining) : desired;
}
} // namespace nx769j_gpu
