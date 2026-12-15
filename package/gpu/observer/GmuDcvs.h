// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J Adreno 750v2, Android power bin 0. Pure preparation, no HFI writes.
#pragma once
#include <stdint.h>

namespace nx_gpu { namespace dcvs {
struct Level {
    uint16_t mhz, gfx;
    uint8_t bus, minimum, maximum;
};
// KGSL order. GMU reserves entry zero and numbers the active levels upwards.
constexpr Level Levels[] = {
    {1000,416,9,9,9}, {950,416,8,7,9}, {903,384,8,7,9}, {834,320,8,7,9},
    {770,256,7,6,9}, {720,224,7,6,9}, {680,192,7,5,9}, {629,144,6,3,7},
    {578,128,5,2,7}, {500,80,5,1,5}, {422,64,5,1,5}, {366,60,3,1,3},
    {310,56,1,1,3}, {231,52,1,1,1},
};
constexpr uint32_t Ddr[] = {0, 2136718, 3000000, 6074218, 6671875, 8171875,
                            10687500, 12449218, 14398437, 16500000};
constexpr unsigned Count = sizeof(Levels) / sizeof(Levels[0]), Buses = sizeof(Ddr) / sizeof(Ddr[0]);
constexpr unsigned Unchanged = 0xff, NoAverage = 0xffff;
struct Command { uint32_t header, ack, performance, bandwidth; };
static_assert(sizeof(Command) == 16, "gen7_hwsched_dcvs_set");

enum class Result { Skip, Prepared, Invalid };

// gen7_bus_ab_quantize uses the highest DDR table entry, with integer
// truncation before clamping. Preserve the driver's exact saturation wrap.
inline uint32_t quantize(bool enabled, uint32_t average) {
    if (!enabled || average == NoAverage) return 0xffff0000u;
    constexpr uint32_t peak = Ddr[Buses - 1] * 4;
    const uint32_t clamped = average > peak / 1000 ? peak / 1000 : average;
    return 0x100u | (uint32_t(uint64_t(clamped) * 65536000u / peak) << 16);
}

// Command as passed to gen7_hfi_send_cmd_async, before sequence allocation.
inline Result prepare(unsigned level, unsigned bus, bool ab, uint32_t average, Command &out) {
    out = {};
    if (level != Unchanged && level >= Count) return Result::Invalid;
    const unsigned perf = level == Unchanged ? Unchanged : Count - level;
    const uint32_t bw = (bus && bus < Buses ? bus : Unchanged) | quantize(ab, average);
    if (perf == Unchanged && bw == 0xffff00ffu) return Result::Skip;
    out = {0x1e, 1, perf, bw};
    return Result::Prepared;
}

// Check the board plan against the live GFX ARC levels. Keep the result
// diagnostic until the speed bin, GMU lifecycle and bandwidth owner are known.
inline bool inspect(const uint16_t *gfx, unsigned count, Command &lowest) {
    lowest = {};
    if (!gfx || count != Count + 1 || gfx[0]) return false;
    for (unsigned i = 0; i < Count; ++i) {
        const auto &l = Levels[i];
        if ((i && l.mhz >= Levels[i-1].mhz) || !l.minimum || l.minimum > l.bus ||
            l.bus > l.maximum || l.maximum >= Buses) return false;
        unsigned j = 1;
        while (j < count && gfx[j] != l.gfx) ++j;
        if (j == count) return false;
    }
    return prepare(Count-1, Levels[Count-1].bus, false, NoAverage, lowest) == Result::Prepared;
}
}} // namespace nx_gpu::dcvs
