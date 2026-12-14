// SPDX-License-Identifier: BSD-2-Clause-Patent
// AP paths from the two pineapple remoteproc interconnects. See
// docs/official-adsp-bandwidth.md for the QNoC graph and CMD-DB records.
#pragma once
#include "CmdDb.h"

namespace nx769j_power {
struct AdspBandwidth {
    enum : unsigned { Lpass = 1, Crypto = 2, Shared = Lpass | Crypto, Count = 8 };
    struct Entry {
        char name[9];
        uint32_t address, unit;
        uint16_t width;
        uint8_t vcd, paths;
    };
    // Keep the wire format of the auxiliary bytes, including ACV width zero.
    static constexpr Entry entries[Count] = {
        {"LP0", 0x50050, 2400000, 64, 10, Lpass},
        {"CE0", 0x50034,    7935,  8,  6, Crypto},
        {"SN3", 0x5001c,  530000,  8,  3, Crypto},
        {"SN0", 0x50010,  530000, 16,  3, Crypto},
        {"SH1", 0x50008, 4200000, 64,  1, Crypto},
        {"SH0", 0x50004, 4200000, 64,  1, Shared},
        {"MC0", 0x50000, 4200000, 16,  0, Shared},
        {"ACV", 0x50068,       1,  0, 12, Shared}
    };
    struct Pair { uint32_t first, second; } raw[Count]{};
    unsigned matched = 0, completed = 0, changed = 0;

    // Only snapshot the known routes. No physical address or vote data from
    // CMD-DB is ever forwarded to an active command without a full match.
    bool identify(CmdDb &db) {
        matched = 0;
        for (const Entry &e : entries) {
            Resource r{};
            BcmAux aux{};
            if (!db.find(e.name, 5, r, &aux) || r.address != e.address ||
                aux.unit != e.unit || aux.width != e.width || aux.vcd != e.vcd) return false;
            ++matched;
        }
        return true;
    }
};
} // namespace nx769j_power
