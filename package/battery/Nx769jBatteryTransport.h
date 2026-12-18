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
    if (!sample.supply(nowMs, supply) || !sample.charger(nowMs, charger)) {
        return false;
    }

    out.size = sizeof(out);
    out.percent_hundredths = sample.value[Battmgr::Capacity];
    out.voltage_uv = supply.value[Battmgr::Voltage];
    out.current_ua = batteryCurrentUaFromAndroid(sample.value[Battmgr::Current]);
    out.temperature_hundredths = sample.has(Battmgr::Temperature) ?
        sample.value[Battmgr::Temperature] : INT32_MIN;
    out.present = sample.value[Battmgr::Present];
    out.external = charger.external_connected ? 1 : 0;
    out.status = charger.status;
    out.charge_uah = sample.has(Battmgr::Charge) ? sample.value[Battmgr::Charge] : 0;
    out.full_uah = sample.has(Battmgr::Full) ? sample.value[Battmgr::Full] : 0;
    out.design_uah = sample.has(Battmgr::Design) ? sample.value[Battmgr::Design] : 0;
    out.cycles = sample.has(Battmgr::Cycles) ? sample.value[Battmgr::Cycles] : 0;
    out.usb_type = charger.usb_type;
    out.usb_voltage_uv = charger.input_mv * 1000;
    out.usb_current_ua = charger.input_ma * 1000;
    out.usb_volt_max_uv = charger.input_max_mv * 1000;
    out.usb_curr_max_ua = charger.input_max_ma * 1000;
    out.usb_icl_ua = charger.input_limit_ma * 1000;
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
