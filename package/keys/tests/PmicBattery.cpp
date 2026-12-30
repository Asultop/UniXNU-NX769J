// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "PmicBattery.h"

#include <assert.h>
#include <limits.h>
#include <string.h>

static nx769j_scpq::Snapshot usbPower()
{
	nx769j_scpq::Snapshot power = {};
	power.state = 0x1983;
	power.path = 0x04;
	power.usb = 0xe2;
	power.selector = 1;
	power.plug = 0x63;
	power.reason = 4;
	power.watchdog = 0x1f81;
	power.command = 1;
	power.status0f = 1;
	power.batifRt = 0;
	power.fastTimer = 9;
	power.iclMax = 30;
	power.iclFinal = 13;
	power.miscTemp = 0x02;
	power.usbinRt = 0x11;
	return power;
}

static nx769j_qbg::Sample qbgSample(uint16_t current)
{
	nx769j_qbg::Sample sample = {};
	sample.ocv[0] = 0x58b8;
	sample.ocv[1] = 0x56cc;
	sample.ibat = current;
	sample.ibat2 = 0x8000;
	sample.mode = 0;
	return sample;
}

int main()
{
	nx769j_scpq::Snapshot power = usbPower();
	nx769j_qbg::Sample gauge = qbgSample(0xc079);
	struct nx769j_battery_state state = {};

	assert(nx769j_pmic_battery::fromPmic(power, gauge, 1, &state));
	assert(state.size == sizeof(state));
	assert(state.present == 1 && state.external == 1 && state.status == 1);
	assert(state.voltage_uv == 4324000);
	assert(state.percent_hundredths == 9500);
	assert(nx769j_pmic_battery::currentMilliamps(0xc079, 1) == -9926);
	assert(state.current_ua == 0);
	assert(state.charge_uah == -1);
	assert(state.usb_icl_ua == 650000);
	assert(state.usb_curr_max_ua == 650000);
	assert(state.temperature_hundredths == INT32_MIN);

	power.state = 0x0087;
	assert(nx769j_pmic_battery::fromPmic(power, gauge, 1, &state));
	assert(state.external == 1 && state.status == 3);

	power.state = 0x1005;
	assert(nx769j_pmic_battery::fromPmic(power, gauge, 1, &state));
	assert(state.status == 4);

	power = usbPower();
	power.path = power.usb = power.plug = power.usbinRt = 0;
	assert(nx769j_pmic_battery::fromPmic(power, gauge, 1, &state));
	assert(state.external == 0 && state.status == 0);
	assert(state.usb_voltage_uv == 0 && state.usb_icl_ua == 0);

	power = usbPower();
	gauge.ibat = 0x007a;
	assert(nx769j_pmic_battery::fromPmic(power, gauge, 1, &state));
	assert(nx769j_pmic_battery::currentMilliamps(0x007a, 1) == 74);
	assert(state.current_ua == 0);
	gauge.ibat = 0xc079;
	assert(nx769j_pmic_battery::fromPmic(power, gauge, 0, &state));
	assert(state.current_ua == 0);

	power.batifRt = 0x02;
	assert(!nx769j_pmic_battery::fromPmic(power, gauge, 1, &state));
	power = usbPower();
	gauge.ocv[0] = gauge.ocv[1] = 0;
	assert(!nx769j_pmic_battery::fromPmic(power, gauge, 1, &state));
	return 0;
}
