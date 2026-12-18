// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "../../../firmware/charger/Nx769jChargerProof.h"

#ifdef __cplusplus
extern "C" {
#endif

// The caller has verified the trusted current-boot handoff and irrevocably
// excluded the cold path and every other AP owner, even if start fails.
bool nx769j_pil_service_start(const NX769J_CHARGER_PROOF *proof);
// Called by the battery worker with monotonic uptime in milliseconds.
// True means one new, complete nx769j_battery_state was copied to out.
bool nx769j_pil_service_sample(void *out, unsigned size, uint64_t nowMs);

#ifdef __cplusplus
}
#endif
