// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
using AbsoluteTime = uint64_t;
inline void clock_get_uptime(AbsoluteTime *p) { *p = 100; }
inline void absolutetime_to_nanoseconds(AbsoluteTime now, uint64_t *out) { *out = now * 1000000; }
