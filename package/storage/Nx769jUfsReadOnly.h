// SPDX-License-Identifier: BSD-2-Clause-Patent
// LUN 4 firmware read grant shared with the host modem reader test. The
// verified ShengUfs driver owns the transport; the board adapter bounds LUN 4
// reads before calling native_ufs_part_read.
#pragma once
#include "Nx769jModemPolicy.h"

static nx_modem::Request nxFirmwareRequest;

// Host test hook: a command must match both the active phase and the exact
// request. A stale or modified LUN 4 request never widens to the LUN 0 root.
static bool nxUfsPermitted(const uint8_t *upiu, unsigned direction, uint32_t bytes, unsigned slot = 0)
{
    if (slot || !nxFirmwareRequest.phase) return false;
    return nxFirmwareRequest.allowed(upiu, direction, bytes);
}
