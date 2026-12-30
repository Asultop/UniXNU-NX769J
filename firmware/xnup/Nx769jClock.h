// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J boot clock. The EFI and XNU views use the same physical counter.
#ifndef NX769J_CLOCK_H
#define NX769J_CLOCK_H
#include <stdint.h>

enum { NX_TIME_OK = 1, NX_TIME_NO_SERVICE, NX_TIME_READ_FAILED, NX_TIME_INVALID };
struct nx_boot_clock {
    uint64_t seconds;
    uint64_t ticks;
    uint32_t hz;
    int16_t zone;
    uint16_t status;
    uint64_t utc_at_sample;
    uint32_t rtc_at_sample;
    uint32_t version;
};

// As in NX789J firmware_epoch, EFI local time equals UTC minus TimeZone.
// An unspecified offset passes through unchanged and is reported to XNU.
static inline uint64_t
nx_boot_epoch(unsigned year, unsigned month, unsigned day, unsigned hour,
              unsigned minute, unsigned second, int zone)
{
    static const unsigned short before[] =
        {0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334, 365};
    if (year < 2024 || year > 2099 || month < 1 || month > 12 ||
        hour > 23 || minute > 59 || second > 59) return 0;
    unsigned leap = year % 4 == 0;
    unsigned last = before[month] - before[month - 1] + (month == 2 && leap);
    if (!day || day > last) return 0;
    if (zone == 2047) zone = 0;
    if (zone < -1440 || zone > 1440) return 0;
    uint64_t days = (year - 1970) * 365 + (year - 1969) / 4 +
        before[month - 1] + (month > 2 && leap) + day - 1;
    return (uint64_t)((int64_t)(days * 86400 + hour * 3600 + minute * 60 + second) + zone * 60);
}

static inline int
nx_boot_clock_read(const struct nx_boot_clock *stamp, uint64_t ticks,
                   uint32_t hz, uint64_t *seconds)
{
    if (!stamp || !seconds || stamp->status != NX_TIME_OK ||
        stamp->seconds < 1704067200ULL || stamp->seconds >= 4102444800ULL ||
        !hz || stamp->hz != hz || stamp->ticks > ticks ||
        (stamp->zone != 2047 && (stamp->zone < -1440 || stamp->zone > 1440))) return 0;
    uint64_t elapsed = (ticks - stamp->ticks) / hz;
    if (elapsed > 300) return 0;
    *seconds = stamp->seconds + elapsed;
    return 1;
}

// The counter is not necessarily Unix time. A reset invalidates a saved pair.
// Never consume another board's SDAM offset or change the hardware clock.
static inline int
nx_boot_clock_pmic(const struct nx_boot_clock *stamp, uint32_t raw, uint64_t *seconds)
{
    if (!stamp || !seconds || stamp->version != 1 || !raw || raw == UINT32_MAX) return 0;
    uint64_t now = raw;
    if (stamp->rtc_at_sample || stamp->utc_at_sample) {
        if (!stamp->rtc_at_sample || raw < stamp->rtc_at_sample ||
            stamp->utc_at_sample < 1704067200ULL || stamp->utc_at_sample >= 4102444800ULL)
            return 0;
        now = stamp->utc_at_sample + (raw - stamp->rtc_at_sample);
    }
    if (now < 1704067200ULL || now >= 4102444800ULL) return 0;
    *seconds = now;
    return 1;
}
#endif
