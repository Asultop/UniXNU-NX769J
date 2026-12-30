// SPDX-License-Identifier: BSD-2-Clause-Patent
// Pure NX769J battery policy shared by the kernel publisher and host tests.
#ifndef _PACKAGE_BATTERY_NX769JBATTERYPOLICY_H_
#define _PACKAGE_BATTERY_NX769JBATTERYPOLICY_H_

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "Nx769jBattery.h"

/* Explicit diagnostic override only. The complete later capture disproved this
 * window as a live gauge; nx769j-batt=2 uses PMIC GLINK Battmgr instead. */
#define NX769J_GAUGE_PPID       0x0060u
#define NX769J_GAUGE_REGISTER   0xa0u
#define NX769J_GAUGE_SHADOW      6u
#define NX769J_BATT_TEMP_INVALID INT32_MIN
#define NX769J_BATT_MIN_TEMP_HUNDREDTHS (-4000)
#define NX769J_BATT_MAX_TEMP_HUNDREDTHS 12500
#define NX769J_BATT_NOTIFY_MIN_MS       60000u
#define NX769J_BATT_NOTIFY_TEMP_DELTA   100
#define NX769J_BATT_NOTIFY_VOLT_DELTA_MV 50

/* Diagnostic readings allow a negative discharge current. Reject incomplete
 * and overflowing input before multiplying mV and mA by 1000. */
static inline bool
nx769j_battery_reading(const char *p, int values[5])
{
    const int maxima[5] = {100, 12000, 20000, 1, 4};
    if (!p || !values) return false;
    for (int field = 0; field < 5; ++field) {
        if (*p != ' ') return false;
        while (*p == ' ') ++p;
        const bool negative = field == 2 && *p == '-';
        if (negative) ++p;
        if (*p < '0' || *p > '9') return false;
        int value = 0;
        do {
            value = value * 10 + (*p++ - '0');
            if (value > maxima[field]) return false;
        } while (*p >= '0' && *p <= '9');
        values[field] = negative ? -value : value;
    }
    while (*p == ' ' || *p == '\r' || *p == '\n') ++p;
    return !*p && values[1] > 0;
}

struct nx769j_battery_notify_state {
	bool valid;
	int percent;
	int external;
	bool charging;
	bool fully_charged;
	int32_t status;
	int32_t temp_hundredths;
	int32_t volt_mv;
	uint64_t last_notify_ms;
};

enum nx769j_battery_gauge_result {
	NX769J_BATTERY_GAUGE_MISSING = 0,
	NX769J_BATTERY_GAUGE_TORN,
	NX769J_BATTERY_GAUGE_AMBIGUOUS,
	NX769J_BATTERY_GAUGE_VALID,
};

static inline bool
nx769j_battery_boot_publish(unsigned mode)
{
	/* Mode 1 inventories the bus. Mode 2 publishes the identified gauge. */
	return mode == 2;
}

static inline int32_t
nx769j_battery_microvolts_from(uint16_t count, bool sram)
{
	return (int32_t) ((int64_t) count * (sram ? 244141 : 122070) / 1000);
}

static inline bool
nx769j_battery_plausible_cell(int32_t uv)
{
	return uv >= 3000000 && uv <= 4500000;
}

static inline bool
nx769j_battery_temperature_valid(int32_t hundredths)
{
	return hundredths != NX769J_BATT_TEMP_INVALID &&
	    hundredths >= NX769J_BATT_MIN_TEMP_HUNDREDTHS &&
	    hundredths <= NX769J_BATT_MAX_TEMP_HUNDREDTHS;
}

static inline bool
nx769j_battery_should_notify(struct nx769j_battery_notify_state *state,
    bool throttle, int percent, int external, bool charging, bool fully_charged,
    int32_t status, int32_t temp_hundredths, int32_t volt_mv, uint64_t now_ms)
{
	bool notify = false;

	if (state == NULL || !state->valid || !throttle) {
		notify = true;
	} else {
		int64_t dtemp = (int64_t) temp_hundredths - (int64_t) state->temp_hundredths;
		int64_t dvolt = (int64_t) volt_mv - (int64_t) state->volt_mv;
		if (dtemp < 0) {
			dtemp = -dtemp;
		}
		if (dvolt < 0) {
			dvolt = -dvolt;
		}
		if (percent != state->percent || external != state->external ||
		    charging != state->charging || fully_charged != state->fully_charged ||
		    status != state->status || dtemp >= NX769J_BATT_NOTIFY_TEMP_DELTA ||
		    dvolt >= NX769J_BATT_NOTIFY_VOLT_DELTA_MV ||
		    now_ms < state->last_notify_ms ||
		    now_ms - state->last_notify_ms >= NX769J_BATT_NOTIFY_MIN_MS) {
			notify = true;
		}
	}
	if (notify && state != NULL) {
		state->valid = true;
		state->percent = percent;
		state->external = external;
		state->charging = charging;
		state->fully_charged = fully_charged;
		state->status = status;
		state->temp_hundredths = temp_hundredths;
		state->volt_mv = volt_mv;
		state->last_notify_ms = now_ms;
	}
	return notify;
}

static inline int
nx769j_battery_voltage_curve(int32_t uv, bool interpolate)
{
	static const int32_t table[][2] = {
		{ 4350000, 100 }, { 4150000, 95 }, { 4050000, 85 },
		{ 3950000, 70 }, { 3870000, 55 }, { 3800000, 40 },
		{ 3740000, 30 }, { 3680000, 20 }, { 3550000, 10 },
		{ 3400000, 3 }, { 3300000, 0 },
	};

	for (unsigned i = 0; i < sizeof(table) / sizeof(table[0]); i++) {
		if (uv >= table[i][0]) {
			if (interpolate && i != 0) {
				const int32_t span = table[i - 1][0] - table[i][0];
				const int32_t rise = table[i - 1][1] - table[i][1];
				return table[i][1] + ((uv - table[i][0]) * rise + span / 2) / span;
			}
			return (int) table[i][1];
		}
	}
	return 0;
}

static inline int
nx769j_battery_percent_from_voltage(int32_t uv)
{
	return nx769j_battery_voltage_curve(uv, false);
}

static inline enum nx769j_battery_gauge_result
nx769j_battery_decode_gauge(const uint8_t *window, uint32_t bytes,
    bool *sram, int32_t *uv)
{
	uint16_t value, copy;
	int32_t direct, shadow;
	bool direct_ok, shadow_ok;

	if (window == NULL || bytes < NX769J_GAUGE_SHADOW + 2) {
		return NX769J_BATTERY_GAUGE_MISSING;
	}
	value = (uint16_t) (window[0] | window[1] << 8);
	copy = (uint16_t) (window[NX769J_GAUGE_SHADOW] |
	    window[NX769J_GAUGE_SHADOW + 1] << 8);
	if (value != copy) {
		return NX769J_BATTERY_GAUGE_TORN;
	}
	direct = nx769j_battery_microvolts_from(value, false);
	shadow = nx769j_battery_microvolts_from(value, true);
	direct_ok = nx769j_battery_plausible_cell(direct);
	shadow_ok = nx769j_battery_plausible_cell(shadow);
	if (direct_ok == shadow_ok) {
		return NX769J_BATTERY_GAUGE_AMBIGUOUS;
	}
	if (sram != NULL) {
		*sram = shadow_ok;
	}
	if (uv != NULL) {
		*uv = shadow_ok ? shadow : direct;
	}
	return NX769J_BATTERY_GAUGE_VALID;
}

#endif
