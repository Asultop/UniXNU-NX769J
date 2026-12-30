// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J stock DTBO 16 and live overlay 15. These are observation windows.
#pragma once
#include <stdint.h>

namespace nx_fan_route {
constexpr unsigned enable = 173, tach = 174, pwmGPIO = 0x190, pwmLPG = 0x1eb;
constexpr uint64_t tlmm = 0xf100000, config = 0xc42d000;
constexpr unsigned offsets[] = {4, 5, 0x40, 0x41, 0x42, 0x44, 0x45, 0x46};
struct Peripheral {
    unsigned id, owner;
    uint8_t values[8];
    bool valid;
    bool compatible(unsigned ppid) const {
        if (!valid || owner || id >= 1024) return false;
        if (ppid == pwmGPIO) return values[0] == 0x10 && values[1] >= 0x10 && values[1] <= 0x15;
        return ppid == pwmLPG && values[0] == 0x13 && (values[1] == 0xb || values[1] == 0xc);
    }
};

template<class Identity, class Read>
bool observe(unsigned ppid, int id, Identity identity, Read read, Peripheral &out)
{
    out = {};
    if ((ppid != pwmGPIO && ppid != pwmLPG) || id < 0 || id >= 1024) return false;
    Peripheral seen{};
    seen.id = unsigned(id);
    for (unsigned pass = 0; pass < 2; ++pass) {
        unsigned owner;
        if (!identity(ppid, seen.id, owner) || owner > 7 || (pass && owner != seen.owner)) return false;
        seen.owner = owner;
        for (unsigned i = 0; i < 8; ++i) {
            // GPIO MODE and VIN are not present at all LPG subtypes.
            if (ppid == pwmLPG && i == 2) continue;
            uint8_t v = 0;
            if (!read(id, offsets[i], v) || (pass && v != seen.values[i])) return false;
            seen.values[i] = v;
        }
    }
    unsigned owner;
    if (!identity(ppid, seen.id, owner) || owner != seen.owner) return false;
    seen.valid = true;
    out = seen;
    return true;
}
}
