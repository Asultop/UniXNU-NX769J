// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

struct Nx769jRunnable {
    uint64_t blockedBase, lastWake;
    uint32_t switches, migrations;
};

#ifdef __cplusplus
extern "C"
#endif
uint64_t nx769j_gpu_runtime_self(struct Nx769jRunnable *);
