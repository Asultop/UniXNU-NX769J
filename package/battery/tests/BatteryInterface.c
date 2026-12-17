// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Nx769jBattery.h"

_Static_assert(sizeof(struct nx769j_battery_state) == 96, "battery ABI size changed");

int main(void)
{
	return sizeof(((struct nx769j_battery_state *)0)->size) != sizeof(uint32_t);
}
