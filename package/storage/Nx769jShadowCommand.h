// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>
// Inspect the final command before any submission to the host controller.
static inline bool nxShadowCommand(const uint8_t *u, unsigned direction, uint32_t bytes) {
    if (!u || direction == 1 || direction > 2) return false;
    if (u[0] != 1) return !direction && !bytes && (u[0] == 0 || u[0] == 0x16);
    if (!direction) return !bytes && !u[1] && (u[16] == 0 || (u[16] == 0x1b && u[2] == 0xd0));
    const uint32_t count = uint32_t(u[23]) * 256 + u[24];
    return u[1] == 0x40 && u[16] == 0x28 && count && bytes == count * 4096;
}
