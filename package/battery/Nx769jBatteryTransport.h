// SPDX-License-Identifier: BSD-2-Clause-Patent
// Translate one fresh PMIC GLINK sample into the board's IOPMPowerSource state.
// Firmware owns charger control; this layer only copies qualified readings.
#ifndef _PACKAGE_BATTERY_NX769JBATTERYTRANSPORT_H_
#define _PACKAGE_BATTERY_NX769JBATTERYTRANSPORT_H_

#include <stdbool.h>
#include <stdint.h>

#include "Nx769jBattery.h"
#include "adsp/Battmgr.h"

namespace nx769j_power {

/* NX769J firmware reports positive CURRENT_NOW while charging, matching the
 * board ABI and IOPMPowerSource convention. Preserve the signed wire value. */
static inline int32_t
batteryCurrentUaFromAndroid(int32_t androidUa)
{
    return androidUa;
}

static inline bool
batteryStateFromSample(const Battmgr::Sample &sample, uint64_t nowMs,
    nx769j_battery_state &out)
{
    out = {};
    Battmgr::Supply supply{};
    Battmgr::Sample::Charger charger{};
    if (!sample.charger(nowMs, charger, supply)) {
        return false;
    }

    out.size = sizeof(out);
    out.percent_hundredths = sample.value[Battmgr::Capacity];
    out.voltage_uv = supply.value[Battmgr::Voltage];
    out.current_ua = batteryCurrentUaFromAndroid(supply.value[Battmgr::Current]);
    out.temperature_hundredths = sample.value[Battmgr::Temperature];
    out.present = sample.value[Battmgr::Present];
    out.external = charger.external_connected ? 1 : 0;
    // The 96-byte ABI has no suspend flag. Report NOT_CHARGING for an
    // unconfirmed CHARGING indication and leave the wire status in Sample.
    out.status = charger.status == 1 && !charger.charging ? 3 : charger.status;
    out.charge_uah = supply.value[Battmgr::Charge];
    out.full_uah = supply.value[Battmgr::Full];
    out.design_uah = supply.value[Battmgr::Design];
    out.cycles = supply.value[Battmgr::Cycles];
    out.usb_type = charger.usb_type;
    if (charger.external_connected) {
        out.usb_voltage_uv = supply.value[Battmgr::UsbVoltage];
        out.usb_current_ua = supply.value[Battmgr::UsbCurrent];
        out.usb_volt_max_uv = supply.value[Battmgr::UsbVoltageMax];
        out.usb_curr_max_ua = supply.value[Battmgr::UsbCurrentMax];
        out.usb_icl_ua = supply.value[Battmgr::UsbInputCurrentLimit];
    }
    out.usb_adap_type = charger.adapter_type;
    out.usb_real_type = charger.real_type;
    out.usb_temp_deci_c = charger.input_temperature;
    out.usb_typec_compliant = charger.typec_compliant;
    out.usb_scope = 0;
    out.typec_cc_orient = charger.typec_orientation;
    return true;
}

} // namespace nx769j_power

#endif
