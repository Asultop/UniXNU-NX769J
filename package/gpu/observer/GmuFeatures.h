// SPDX-License-Identifier: BSD-2-Clause-Patent
// Gen7 9.1, bin 0. Private templates with no AOP or GMU access.
#pragma once
#include "GmuDcvs.h"

namespace nx_gpu { namespace features {
// qcom,acd-level in KGSL order. The 950 MHz node has no property.
constexpr uint32_t Levels[] = {
    0x882a5ffd, 0, 0x882a5ffd, 0x882a5ffd, 0x882a5ffd, 0x882a5ffd, 0x882a5ffd,
    0x882a5ffd, 0x882c5ffd, 0xc02a5ffd, 0xc02d5ffd, 0xc02e5ffd, 0xc82c5ffd, 0xc82f5ffd,
};
constexpr unsigned AcdWords = 69;
struct Acd { uint32_t words[AcdWords]; };
static_assert(sizeof(Levels) / sizeof(Levels[0]) == dcvs::Count && dcvs::Count < 32,
              "one ACD mask bit per active GMU level");
static_assert(sizeof(Acd) == 0x114, "Gen7 ACD request");

// gen7_gmu_acd_probe packs present entries in increasing GMU order.
// The mask retains the original level numbers. Level zero stays reserved.
inline bool build(const uint32_t (&levels)[dcvs::Count], Acd &out) {
    out = {{7, 1, 0, 1, 0}};
    for (unsigned i = 0; i < dcvs::Count; ++i) {
        const uint32_t value = levels[dcvs::Count - 1 - i];
        if (!value) continue;
        out.words[2] |= 2u << i;
        out.words[5 + out.words[4]++] = value;
    }
    return out.words[4] != 0;
}

// ACD needs a confirmed AOP channel, an enable ACK and a table ACK before
// its set-value. BCL and IFPC use the stock descriptor and probe defaults.
// Runtime overrides and optional features must be resolved before dispatch.
enum Request : unsigned { AcdEnable, AcdValue, Bcl, Ifpc, Feature1, Feature16, Dms, Lpac, Count };
constexpr uint32_t Controls[Count][4] = {
    {11, 12, 1, 0}, {13, 0x70, 0x2c, 0}, {11, 11, 1, 1}, {11, 9, 1, 0x1680},
    {11, 1, 1, 0}, {11, 16, 1, 0}, {11, 27, 1, 0}, {11, 24, 1, 0},
};

// The array is an inventory, not a send order. KGSL checks LPAC after
// core firmware start, hardware fences and preemption on the cold path.
enum class Phase { BeforeCore, AfterPreemption };
constexpr bool allowed(Request request, Phase phase, bool lpac) {
    return request < Count && (request == Lpac ? lpac && phase == Phase::AfterPreemption
                                               : phase == Phase::BeforeCore);
}

// Cold HWSCHED CP messages. The power-up register list is a GPU address,
// separate from the GMU mappings. This encoder never allocates or maps it.
// Use the negotiated DMS value, including fallback on an unsupported feature.
constexpr unsigned CpWords = 11;
struct CpInit { uint32_t words[CpWords]; };
static_assert(sizeof(CpInit) == 44, "Gen7 CP init request");
enum class Engine { Main, Lpac };
inline bool cpInit(Engine engine, bool lpac, bool dms, uint64_t list, CpInit &out) {
    if (!list || (list & 0xfff) || (engine != Engine::Main && !(engine == Engine::Lpac && lpac)))
        return false;
    out = {{engine == Engine::Main ? 0x83u : 0x87u, 0x70970001, 0x08000000, 0x70c80007,
            dms ? 0x14bu : 0x94bu, 3, 0x20000000, 2, uint32_t(list), uint32_t(list >> 32), 0x80000000}};
    return true;
}
}} // namespace nx_gpu::features
