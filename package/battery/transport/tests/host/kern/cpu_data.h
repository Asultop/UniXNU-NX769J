// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
inline void disable_preemption() {
    assert(!preempt);
    ++preempt;
}
inline void enable_preemption() {
    assert(preempt);
    --preempt;
}
