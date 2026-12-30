// SPDX-License-Identifier: BSD-2-Clause-Patent
// Map the read-only SCPQ/QBG snapshot into the iOS power-source ABI.
#pragma once

#include "../battery/Nx769jBattery.h"
#include "../battery/Nx769jBatteryPolicy.h"
#include "Qbg.h"
#include "Scpq.h"

#include <stdint.h>

namespace nx769j_pmic_battery {

// The XBL configuration selects external current sense and the observed
// selector is 1, which uses multiplier 20. Treat an unknown selector as an
// unavailable current rather than inventing a calibrated measurement.
static inline int32_t currentMilliamps(uint16_t raw, int selector)
{
	const int32_t signedRaw = (raw & 0x8000u) ? int32_t(raw) - 0x10000 : int32_t(raw);
	const int multiplier = selector == 1 ? 20 : selector == 2 ? 25 : 0;
	if (!multiplier) return 0;
	return static_cast<int32_t>(
	    (static_cast<int64_t>(signedRaw) * multiplier * 305185) / 10000000);
}

static inline bool externalConnected(const nx769j_scpq::Snapshot &power)
{
	return power.usbValid() && power.usbinPlugged() == 1 && power.plugged() == 1;
}

static inline int chargeStatus(const nx769j_scpq::Snapshot &power, bool external)
{
	if (!external) return 0;
	const unsigned phase = power.state & 7u;
	if (phase == 5u) return 4; // POWER_SUPPLY_STATUS_FULL
	if (phase >= 1u && phase <= 4u) return 1; // charging phases, including FULLON
	return 3; // POWER_SUPPLY_STATUS_NOT_CHARGING
}

static inline int minimumCellMillivolts(const nx769j_qbg::Sample &gauge)
{
	const int first = nx769j_qbg::millivolts(gauge.ocv[0]);
	const int second = nx769j_qbg::millivolts(gauge.ocv[1]);
	if (first <= 0) return second;
	if (second <= 0) return first;
	return first < second ? first : second;
}

static inline bool fromPmic(const nx769j_scpq::Snapshot &power,
    const nx769j_qbg::Sample &gauge, int currentSelector,
    struct nx769j_battery_state *out)
{
	(void) currentSelector; // Retain the diagnostic selector at the transport boundary.
	if (out == nullptr || power.batteryMissing() != 0) return false;
	const int cellMv = minimumCellMillivolts(gauge);
	if (cellMv <= 0) return false;

	const bool external = externalConnected(power);
	const int inputMa = external && power.iclFinalMa() > 0 ? power.iclFinalMa() : 0;

	struct nx769j_battery_state state = {};
	state.size = sizeof(state);
	state.present = 1;
	state.external = external ? 1 : 0;
	state.status = chargeStatus(power, external);
	state.voltage_uv = cellMv * 1000;
	state.percent_hundredths =
	    nx769j_battery_percent_from_voltage(state.voltage_uv) * 100;
	// QBG current polarity has not been verified on NX769J. Houji's
	// Battmgr path does not publish current or time remaining until that
	// calibration is established, so this diagnostic fallback must not
	// influence iOS charging or energy estimates either.
	state.current_ua = 0;
	state.temperature_hundredths = NX769J_BATT_TEMP_INVALID;
	state.charge_uah = -1;
	// SCPQ gives a valid external input but not a calibrated VBUS voltage.
	state.usb_type = external ? 1 : 0;
	state.usb_voltage_uv = external ? 5000000 : 0;
	state.usb_volt_max_uv = external ? 5000000 : 0;
	state.usb_current_ua = 0;
	state.usb_curr_max_ua = inputMa * 1000;
	state.usb_icl_ua = inputMa * 1000;
	state.usb_adap_type = external ? 1 : 0;
	state.usb_real_type = external ? 1 : 0;
	state.usb_temp_deci_c = 0;
	state.usb_typec_compliant = external ? 1 : 0;
	*out = state;
	return true;
}

} // namespace nx769j_pmic_battery
