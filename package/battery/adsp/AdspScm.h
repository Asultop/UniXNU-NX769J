// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J SMCCC transport for the documented ADSP PAS calls. This is only a
// transport: callers must validate the command and own the cold generation.
#pragma once
#include "AdspPas.h"

#if defined(__APPLE__) && defined(__KERNEL__)
#include <IOKit/IOLib.h>
#endif

namespace nx769j_power {
struct AdspScm {
    AdspScmReply operator()(uint32_t fn, uint32_t types, uint32_t id,
                            uint64_t arg, uint32_t length) const {
#if !defined(__aarch64__) && !defined(__arm64__)
        (void)fn; (void)types; (void)id; (void)arg; (void)length;
        return {-1, 0};
#else
        uint64_t first = fn, cookie = 0;
        unsigned busy = 0;
        for (unsigned i = 0; i < 128; ++i) {
            register uint64_t x0 asm("x0") = first, x1 asm("x1") = types;
            register uint64_t x2 asm("x2") = id, x3 asm("x3") = arg;
            register uint64_t x4 asm("x4") = length, x5 asm("x5") = 0;
            register uint64_t x6 asm("x6") = cookie, x7 asm("x7") = 0;
            __asm__ volatile("smc #0" : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3),
                             "+r"(x4), "+r"(x5), "+r"(x6), "+r"(x7)
                             :: "x8", "x9", "x10", "x11", "x12", "x13",
                                "x14", "x15", "x16", "x17", "memory", "cc");
            if (x0 == 1) {
                first = 1;
                cookie = x6;
                continue;
            }
            if (int64_t(x0) == -12 && busy++ < 3) {
                first = fn;
                cookie = 0;
#if defined(__APPLE__) && defined(__KERNEL__)
                IOSleep(30);
#endif
                continue;
            }
            return {int64_t(x0), x1};
        }
        return {-1000, 0};
#endif
    }
};
} // namespace nx769j_power
