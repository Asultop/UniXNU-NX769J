// SPDX-License-Identifier: BSD-2-Clause-Patent
// PM8550 fan request geometry only. No GPIO or LPG access.
#pragma once
#include <stdint.h>

namespace nx769j_fan {
struct Pwm {
    uint32_t periodNs, dutyNs;
    bool enabled;
};

// soc_fan.ko fan_level_show returns the saved level while disabled.
// The saved setting alone gives no evidence of fan motion.
inline unsigned shown(bool enabled, unsigned active, unsigned saved) {
    return enabled ? active : saved;
}
inline bool plan(bool enabled, unsigned level, Pwm &out) {
    out = {};
    if (level > 5) return false;
    const unsigned active = enabled ? level : 0;
    out = {40000, active * 8000, active != 0};
    return true;
}
} // namespace nx769j_fan
