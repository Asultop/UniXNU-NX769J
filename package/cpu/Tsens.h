// SPDX-License-Identifier: BSD-2-Clause-Patent
// SM8650 TM sensor groups from the NX769J vendor_boot and live Android trees.
// The controller layout follows Linux tsens-v2.c. See package/cpu/README.md.
#pragma once

#include <stdint.h>

namespace nx769j_tsens {
constexpr uint64_t Base = 0x0c228000;
constexpr unsigned Stride = 0x1000, Banks = 3, Groups = 5;
constexpr uint32_t Valid = 1u << 21;
constexpr int Missing = -401; // Temperatures are in tenths of a degree Celsius.
constexpr int PolicyTrip = 850; // SoC warning band, independent of skin temperature.
constexpr int PeakTrip = 900;   // Hard stop for a single SoC TSENS sample.
struct ThermalStop {
    bool active = false, consecutive = false;
    uint64_t hotNs = 0;
    bool update(int peak, bool valid, bool late, uint64_t elapsedNs) {
        if (peak >= PeakTrip || ((active || peak >= PolicyTrip) && (!valid || late))) return true;
        if (peak < PolicyTrip - 20) {
            active = false;
            hotNs = 0;
        } else if (peak >= PolicyTrip) {
            if (consecutive) hotNs += elapsedNs;
            active = true;
        } else {
            hotNs = 0;
        }
        consecutive = peak >= PolicyTrip;
        return hotNs >= 1000000000ULL;
    }
};
struct Group {
    unsigned bank, mask;
};
constexpr Group GroupsByDomain[Groups] = {
    {1, 0x0030}, {0, 0x7800}, {1, 0x000e}, {0, 0x07e0}, {2, 0x01fe}
};

inline int decode(uint32_t status)
{
    if (!(status & Valid) || status == UINT32_MAX) return Missing;
    int value = int(status & 0xfffu);
    if (value & 0x800) value -= 4096;
    return value >= -400 && value <= 1500 ? value : Missing;
}

// A partial set cannot exclude a hot spot. Retry just the invalid channel,
// without holding up the governor for the duration of a conversion.
template <class Read>
int hottestGroup(Group group, Read read, unsigned &retries)
{
    int peak = Missing;
    for (unsigned channel = 0; channel < 16; ++channel) {
        if (!(group.mask & (1u << channel))) continue;
        const unsigned offset = group.bank * Stride + 0xa0 + 4 * channel;
        uint32_t raw = read(offset);
        for (unsigned i = 0; i < 2 && !(raw & Valid); ++i) {
            ++retries;
            raw = read(offset);
        }
        const int value = decode(raw);
        if (value == Missing) return Missing;
        if (value > peak) peak = value;
    }
    return peak;
}

template <class Read>
int hottest(unsigned id, Read read, unsigned &retries)
{
    return id < Groups ? hottestGroup(GroupsByDomain[id], read, retries) : Missing;
}

// ZornTsens441 / NX721JRuntime12 includes the four CPUSS channels
// outside of the per-core groups. Include these in the global peak only.
constexpr Group Cpuss{0, 0x001e};
static_assert((GroupsByDomain[1].mask | GroupsByDomain[3].mask | Cpuss.mask) == 0x7ffe &&
              (GroupsByDomain[0].mask | GroupsByDomain[2].mask) == 0x003e &&
              GroupsByDomain[4].mask == 0x01fe, "Z60U channel mask");

// The governor passes a count of usable non-boost rows. The cap is a zero-based
// index into that filtered list, never an EPSS hardware index. Sample at 100 ms.
struct Limit {
    unsigned row, cool, warm;
    bool started, elevated;
    unsigned update(unsigned rows, int t)
    {
        constexpr int trip = 700;
        if (!rows) return 0;
        const unsigned top = rows - 1;
        if (!started) {
            row = t != Missing && t < trip ? top : 0;
            started = true;
        }
        if (row > top) row = top;
        if (t == Missing || t >= PeakTrip) {
            row = cool = warm = 0;
            elevated = false;
        } else if (t >= trip + 60) {
            const unsigned step = t >= trip + 120 ? 4 : 2;
            if (elevated) row = row > step ? row - step : 0;
            elevated = true;
            cool = warm = 0;
        } else if (t >= trip) {
            if (t < trip + 40) elevated = false;
            cool = 0;
            if (++warm >= 2) {
                const unsigned floor = (rows * 6 + 9) / 10 - 1;
                if (row > floor) --row;
                warm = 0;
            }
        } else {
            elevated = false;
            warm = 0;
            if (t >= trip - 40) cool = 0;
            else if (++cool >= 8) {
                if (row < top) ++row;
                cool = 0;
            }
        }
        return row;
    }
};
} // namespace nx769j_tsens
