// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../cpu/Fan.h"

extern "C" unsigned fan_shown(unsigned enabled, unsigned active, unsigned saved) {
    return nx769j_fan::shown(enabled != 0, active, saved);
}
extern "C" int fan_plan(unsigned enabled, unsigned level, unsigned *out) {
    nx769j_fan::Pwm p{};
    const bool ok = nx769j_fan::plan(enabled != 0, level, p);
    out[0] = p.periodNs;
    out[1] = p.dutyNs;
    out[2] = p.enabled;
    return ok;
}
