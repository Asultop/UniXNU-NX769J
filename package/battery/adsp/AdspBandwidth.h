// SPDX-License-Identifier: BSD-2-Clause-Patent
// AP paths from the two pineapple remoteproc interconnects. See
// docs/official-adsp-bandwidth.md for the QNoC graph and CMD-DB records.
#pragma once
#include "CmdDb.h"

namespace nx769j_power {
struct AdspBandwidth {
    enum : unsigned { Lpass = 1, Crypto = 2, Shared = Lpass | Crypto };
    // IDs also index the diagnostic rows. Keep their wire order stable.
    enum : unsigned { LP0, CE0, SN3, SN0, SH1, SH0, MC0, ACV, Count };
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

// Active-command evidence and wire format for AdspBandwidthTransaction.
struct AdspBcm {
    static constexpr uint32_t Payload = 0x0fffffff, Valid = 1u << 29, Commit = 1u << 30;
    // R311 retained bit 3 on the AP memory path before any local BCM
    // request. Keep it independent of the Pineapple enable and perf bits.
    static constexpr uint32_t AcvMemory = 8, AcvEnable = 1, AcvPerf = 2;
    static constexpr bool acvMask(uint32_t xy) {
        return !(xy & ~(AcvMemory | AcvEnable | AcvPerf)) &&
            (!(xy & AcvPerf) || (xy & AcvEnable));
    }
    // Wire format alone is useful for outbound commands. It is insufficient
    // to authorize a request or mark a saved response as a previous vote.
    static constexpr bool validWord(unsigned id, uint32_t data) {
        using A = AdspBandwidth;
        if (id >= A::Count || (data & ~(Payload | Valid | Commit))) return false;
        const uint32_t xy = data & Payload;
        if (bool(data & Valid) != bool(xy)) return false;
        if (!xy && (id == A::MC0 || id == A::SH0 || id == A::SN0)) return false;
        if (id == A::SH1) return xy <= 1;
        if (id == A::ACV) return acvMask(xy);
        return true;
    }
    // Only the exclusive writer can attest a completed active command. There
    // is deliberately no conversion from the raw DRV2 READ pairs to State.
    enum class Source : unsigned { Unknown, ReadResponse, External, OwnedActive };
    struct Record {
        uint32_t address = 0, data = ~0u;
        Source source = Source::Unknown;

        bool supported(unsigned id) const {
            using A = AdspBandwidth;
            return id < A::Count && source == Source::OwnedActive &&
                   address == A::entries[id].address && validWord(id,data);
        }
    };
    struct State {
        Record rows[AdspBandwidth::Count]{};
        void reset() {
            for (auto &r : rows) r = Record{0,~0u,Source::Unknown};
        }
    };
    struct Command { uint32_t address, data, wait = 0; };
    struct Batch {
        Command commands[AdspBandwidth::Count]{};
        unsigned count = 0;
    };
    // Complete covers every command and slot retirement. Any uncertainty,
    // including a partial VCD, keeps the original batch and reservation.
    enum class Reply : unsigned { Uncertain, NotIssued, Complete };
    enum class Result : unsigned { Ok, Busy, Invalid, Unknown, Lost, NotIssued, Pending };
};
} // namespace nx769j_power
