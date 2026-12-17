// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <assert.h>
#include <stdint.h>

#include "../Nx769jBatteryUi.h"

int
main(void)
{
	uint32_t value;

	assert(nx769j_battery_temperature_deci_kelvin(2200, &value));
	assert(value == 2951u);
	assert(!nx769j_battery_temperature_deci_kelvin(NX769J_BATTERY_MIN_TEMP_HUNDREDTHS - 1, &value));
	assert(!nx769j_battery_temperature_deci_kelvin(NX769J_BATTERY_MAX_TEMP_HUNDREDTHS + 1, &value));
	assert(nx769j_battery_maximum_capacity_percent(3483000, 4500000) == 77u);
	assert(nx769j_battery_maximum_capacity_percent(5000000, 4500000) == 100u);
	assert(nx769j_battery_maximum_capacity_percent(0, 4500000) == 0u);
	assert(nx769j_battery_capacity_mah(3483999) == 3483u);
	assert(nx769j_battery_capacity_mah(3484000) == 3484u);
	assert(nx769j_battery_capacity_mah(-1) == 0u);
	return 0;
}
