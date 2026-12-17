// SPDX-License-Identifier: BSD-2-Clause-Patent
// Pure battery values shared by the NX769J IOPMPowerSource publisher and host tests.
#ifndef _PACKAGE_BATTERY_NX769JBATTERYUI_H_
#define _PACKAGE_BATTERY_NX769JBATTERYUI_H_

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "Nx769jBattery.h"

#define NX769J_BATTERY_MIN_TEMP_HUNDREDTHS (-4000)
#define NX769J_BATTERY_MAX_TEMP_HUNDREDTHS 12500

static inline bool
nx769j_battery_temperature_deci_kelvin(int32_t centi_celsius, uint32_t * deci_kelvin)
{
	if (centi_celsius < NX769J_BATTERY_MIN_TEMP_HUNDREDTHS ||
	    centi_celsius > NX769J_BATTERY_MAX_TEMP_HUNDREDTHS) {
		return false;
	}
	if (deci_kelvin != NULL) {
		*deci_kelvin = (uint32_t) ((centi_celsius + 27315) / 10);
	}
	return true;
}

static inline uint32_t
nx769j_battery_maximum_capacity_percent(int32_t full_uah, int32_t design_uah)
{
	uint64_t percent;

	if (full_uah <= 0 || design_uah <= 0) {
		return 0;
	}
	percent = ((uint64_t) full_uah * 100u + (uint64_t) design_uah / 2u) /
	    (uint64_t) design_uah;
	return percent > 100u ? 100u : (uint32_t) percent;
}

static inline uint32_t
nx769j_battery_capacity_mah(int32_t uah)
{
	return uah > 0 ? (uint32_t) ((uint64_t) uah / 1000u) : 0u;
}

#endif
