// SPDX-License-Identifier: BSD-2-Clause-Patent
// Proves the board adapter resolves to the shared SM8650 contract. The
// sequence itself is covered by kits/Sm8650Platform/tests/Sm8650Watchdog.cpp
// in the shared repository, which scripts/check-sm8650-platform.py runs:
//
//   c++ -std=c++17 -Wall -Wextra -Werror
//       -I drivers/Unixnu-sm8650-common/kits/Sm8650Platform
//       package/tests/WatchdogCore.cpp -o out/WatchdogCore && out/WatchdogCore
#include "../power/WatchdogCore.h"

#include <cassert>
#include <cstdio>

namespace wd = nx769j_wdt;

static unsigned gArmed;

static int32_t smc(uint64_t function, uint64_t arg, uint64_t, uint64_t *state)
{
	if (state) *state = 0;
	switch (function) {
	case wd::kSetTime:
		return 0;
	case wd::kControl:
		gArmed = unsigned(arg) == wd::kControlEnable ? 1u : 0u;
		return 0;
	case wd::kPing:
		return gArmed ? 0 : -1;
	default:
		return 0;
	}
}

int main()
{
	// The board name and the shared name are the same types, so a board driver
	// can pass the shared entry point straight through.
	static_assert(sizeof(wd::Sequence) == sizeof(sm8650_wdt::Sequence), "adapter must alias the shared type");
	const wd::Smc call = {smc};
	wd::Sequence sequence = {&call, wd::kDefaultWindowMs, false, 0, 0, 0, 0};
	assert(sequence.arm() == wd::Ok && gArmed == 1);
	assert(sequence.refresh() == wd::Ok);
	assert(sequence.disarm() == wd::Ok && gArmed == 0);
	assert(sequence.refresh() == wd::NotArmed);
	std::puts("PASS NX769J watchdog adapter resolves to the shared SM8650 contract");
	return 0;
}
