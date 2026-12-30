// SPDX-License-Identifier: BSD-2-Clause-Patent
// PMK8550 RTC at SID 0, 0x6100. Read only through the existing key observer.
#pragma once
#include <stdint.h>
#include "../../firmware/xnup/Nx769jClock.h"

namespace nx769j_rtc {
constexpr unsigned ppid = 0x061;
constexpr unsigned control = 0x46, counter = 0x48;
enum Result : unsigned { Valid, NoRoute, Bus, Disabled, Unstable, Invalid, Reset };

template<class Read>
Result sample(int apid, Read read, uint32_t &seconds)
{
    seconds = 0;
    if (apid < 0 || apid >= 1024) return NoRoute;
    uint8_t enabled = 0;
    if (!read(apid, control, &enabled)) return Bus;
    if (!(enabled & 0x80) || enabled == 0xff) return Disabled;
    uint32_t first = 0;
    if (!read(apid, counter, &first)) return Bus;
    if (!first || first == UINT32_MAX) return Invalid;
    for (unsigned i = 0; i < 4; ++i) {
        uint32_t next = 0;
        if (!read(apid, counter, &next)) return Bus;
        if (next < first) return Reset;
        if (next == UINT32_MAX) return Invalid;
        if (next - first <= 1) {
            if (!read(apid, control, &enabled)) return Bus;
            if (!(enabled & 0x80) || enabled == 0xff) return Disabled;
            seconds = next;
            return Valid;
        }
        first = next;
    }
    return Unstable;
}

struct BootTime {
    uint64_t seconds;
    const char *source;
    bool calibrated;
};

inline BootTime choose(const nx_boot_clock &stamp, Result status, uint32_t raw,
                       uint64_t ticks, uint32_t hz)
{
    constexpr uint64_t start = 1704067200ULL, end = 4102444800ULL;
    if (stamp.version != 1) return {0, "floor", false};
    const bool saved = stamp.rtc_at_sample && stamp.rtc_at_sample != UINT32_MAX &&
        stamp.utc_at_sample >= start && stamp.utc_at_sample < end;
    // PMK8550 normally reports seconds since power-on. Never add a saved
    // offset for that domain to a counter which now reports a Unix epoch.
    const bool changed = saved && stamp.rtc_at_sample < start && raw >= start;
    uint64_t pmic = 0, efi = 0;
    const bool fromPmic = status == Valid && !changed && nx_boot_clock_pmic(&stamp, raw, &pmic);
    const bool fromEfi = nx_boot_clock_read(&stamp, ticks, hz, &efi) && efi < end;
    if (fromPmic && (!fromEfi || efi <= pmic + 2))
        return {pmic, saved ? "pmic-offset" : "pmic", true};
    if (fromEfi && (!saved || efi >= stamp.utc_at_sample)) return {efi, "efi", true};
    // A reset loses the elapsed interval. The last trusted UTC is only a
    // lower bound until a fresh calibration or a system time update arrives.
    if (saved) return {stamp.utc_at_sample, "saved-floor", false};
    return {0, "floor", false};
}
}
