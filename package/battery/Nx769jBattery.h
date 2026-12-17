// SPDX-License-Identifier: BSD-2-Clause-Patent
// The reading the NX769J battery service publishes.
//
// One struct crosses the boundary: the side that knows where the numbers come
// from fills it, Nx769jBatteryReport() turns it into an IOPMPowerSource. The
// size field is checked on both sides, so a layout change is a logged refusal
// rather than a plausible wrong percentage.
#ifndef _PACKAGE_BATTERY_NX769JBATTERY_H_
#define _PACKAGE_BATTERY_NX769JBATTERY_H_

#include <stdint.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

struct nx769j_battery_state {
	uint32_t size;
	int32_t percent_hundredths;      /* 10000 = full, the gauge's own percentage */
	int32_t voltage_uv;
	int32_t current_ua;              /* more than 0 while the battery takes charge */
	int32_t temperature_hundredths;
	int32_t present, external, status;   /* status 1 = charging */
	int32_t charge_uah, full_uah, design_uah, cycles;
	int32_t usb_type;
	int32_t usb_voltage_uv, usb_current_ua;
	int32_t usb_volt_max_uv;
	int32_t usb_curr_max_ua;
	int32_t usb_icl_ua;
	int32_t usb_adap_type;
	int32_t usb_real_type;
	int32_t usb_temp_deci_c;
	int32_t usb_typec_compliant;
	int32_t usb_scope;
	int32_t typec_cc_orient;
};

/* Publishes the reading and registers AppleSmartBattery on the first valid call. */
void Nx769jBatteryReport(const void * state, unsigned size);
/* Attaches the service without registering an empty reading. */
bool Nx769jBatteryStart(void);

#ifdef __cplusplus
}
#endif

#endif
