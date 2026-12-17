// SPDX-License-Identifier: BSD-2-Clause-Patent
// The NX769J name for the shared SM8650 Gunyah watchdog contract.
//
// The contract itself lives in the shared SoC repository and is committed
// there (drivers/Unixnu-sm8650-common, kits/Sm8650Platform/Sm8650Watchdog.h),
// because the four SMCs and their ordering are properties of SM8650 rather
// than of this board. See package/power/README.md for the include path and the
// host check that compiles it.
//
// Board policy stays here: which boot argument arms the watchdog, what a console
// line reports, and when the sequence is disarmed.
#pragma once

#include "Sm8650Watchdog.h"

namespace nx769j_wdt = sm8650_wdt;
