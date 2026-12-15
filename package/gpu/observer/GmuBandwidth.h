// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J Gen7 HWSCHED DDR and CNOC table. No RPMh or queue writes.
#pragma once
#include "GmuDcvs.h"
#include "../../battery/adsp/CmdDb.h"

namespace nx_gpu { namespace bandwidth {
struct Resource {
    char name[9];
    uint32_t address, unit;
    uint16_t width, divisor;
    uint8_t vcd;
};
// Keep KGSL order. The GPU uses a different voter from the ADSP proxy.
constexpr Resource Routes[] = {
    {"SH0", 0x50004, 4200000, 64, 16, 1},
    {"MC0", 0x50000, 4200000, 16,  4, 0},
    {"ACV", 0x50068,       1,  0,  0, 12},
    {"CN0", 0x50030,  140000,  4,  4, 5},
};
constexpr uint32_t Cnoc[] = {0, 100};
constexpr unsigned Words = 160;
struct Table { uint32_t words[Words]; };
static_assert(sizeof(Table) == 0x280 && dcvs::Buses == 10, "70901 bandwidth request");

inline bool identify(nx769j_power::CmdDb &db) {
    for (const auto &r : Routes) {
        nx769j_power::Resource address{};
        nx769j_power::BcmAux aux{};
        if (!db.find(r.name, 5, address, &aux) || address.address != r.address ||
            aux.unit != r.unit || aux.width != r.width || aux.vcd != r.vcd) return false;
    }
    return true;
}

// Every route ends a distinct VCD. For ACV, Gen7 9.1 uses the core's
// performance mask (4) at DDR index 6 and above. Zero still commits.
constexpr uint32_t Commit = 1u << 30, Valid = 1u << 29;
constexpr uint32_t vote(unsigned route, unsigned index, uint32_t rate) {
    if (!rate) return Commit;
    if (route == 2) return Commit | Valid | (index >= 6 ? 4u : 0u);
    const Resource &r = Routes[route];
    const uint64_t scaled = (uint64_t(rate) * r.width / r.divisor) * 1000 / r.unit;
    const uint32_t value = !scaled ? 1 : scaled > 0x3fff ? 0x3fff : uint32_t(scaled);
    return Commit | Valid | (value << 14) | value;
}

inline void build(Table &out) {
    out = {{3, dcvs::Buses, 1, 3, 1, 7}};
    out.words[6] = Routes[3].address;
    for (unsigned row = 0; row < 2; ++row)
        out.words[12 + 6 * row] = vote(3, row, Cnoc[row]);
    for (unsigned column = 0; column < 3; ++column) {
        out.words[24 + column] = Routes[column].address;
        for (unsigned row = 0; row < dcvs::Buses; ++row)
            out.words[32 + 8 * row + column] = vote(column, row, dcvs::Ddr[row]);
    }
}
}} // namespace nx_gpu::bandwidth
