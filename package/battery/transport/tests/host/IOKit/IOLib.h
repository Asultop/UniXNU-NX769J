// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <cstdio>
#include <cstdint>
#include <cassert>
inline thread_local int preempt;
inline void IODelay(unsigned delay) { assert(!preempt && delay == 10); }
