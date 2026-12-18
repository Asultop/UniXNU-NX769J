// SPDX-License-Identifier: BSD-2-Clause-Patent
// Pure planning/table logic for the NX769J display stream's inherited context.
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace nx769j_dpu_smmu {

constexpr uint64_t kSmmuBase = 0x15000000ull;
constexpr uint32_t kSmmuBytes = 0xd0000;
constexpr uint32_t kWindow = 0x10000000u;
constexpr uint32_t kSlots = 8;
constexpr uint32_t kSlotBytes = 32u << 20;
constexpr uint32_t kSlotTables = kSlotBytes >> 21;
// The firmware may fetch anywhere in cont_splash_region. Keep exactly those
// 43 MiB identity mapped, including the unaligned first and last 2 MiB spans.
constexpr uint32_t kSplash = 0xe3940000u;
constexpr uint32_t kSplashEnd = kSplash + 0x02b00000u;
constexpr uint32_t kSplashTables = ((kSplashEnd - 1) >> 21) - (kSplash >> 21) + 1;
constexpr uint32_t kSplashL2 = 2u + kSlots * kSlotTables;
constexpr uint32_t kTableBytes = (kSplashL2 + 1 + kSplashTables) * 4096u;
constexpr uint16_t kStream = 0x1c00;
constexpr uint32_t kFaults = 0xc00001feu;

struct Probe {
    uint32_t groups;
    uint32_t valid;
    uint32_t inputBits;
    uint32_t paSize;
    uint32_t asid;
    uint32_t banks;
    uint32_t pages;
    uint32_t slot;
    uint32_t bank;
    uint32_t smr;
    uint32_t s2cr;
    uint32_t cbar;
    uint32_t cba2r;
    uint32_t sctlr;
};

inline uint32_t addressBits(uint32_t encoded)
{
    switch (encoded & 15u) {
    case 0: return 32;
    case 1: return 36;
    case 2: return 40;
    case 3: return 42;
    case 4: return 44;
    case 5: return 48;
    default: return 0;
    }
}

inline uint32_t minimumAddressBits(uint32_t idr2)
{
    uint32_t bits = 48;
    for (uint32_t shift = 0; shift <= 8; shift += 4) {
        const uint32_t value = addressBits(idr2 >> shift);
        if (!value) return 0;
        if (value < bits) bits = value;
    }
    return bits;
}

template <class Read>
bool inspect(Read &read, Probe &out)
{
    const uint32_t id0 = read(kSmmuBase + 0x20);
    const uint32_t id1 = read(kSmmuBase + 0x24);
    const uint32_t id2 = read(kSmmuBase + 0x28);
    const uint32_t banks = id1 & 255u;
    const uint32_t pages = 1u << (((id1 >> 28) & 7u) + 1);
    const uint32_t inputBits = minimumAddressBits(id2);
    if ((read(kSmmuBase) & 0x9u) || !(id0 & (1u << 30)) || !(id0 & (1u << 27)) ||
        !(id2 & (1u << 12)) || (id1 & (1u << 31)) || !banks || banks > 128 ||
        !inputBits || (uint64_t(pages) + banks) * 4096u > kSmmuBytes ||
        uint64_t(kWindow) + uint64_t(kSlots) * kSlotBytes > (1ull << inputBits))
        return false;

    const uint32_t groups = id0 & 255u;
    if (!groups || groups > 128) return false;
    bool routed[128]{};
    Probe found{};
    found.groups = groups;
    found.banks = banks;
    found.pages = pages;
    found.inputBits = inputBits;
    found.paSize = (id2 >> 4) & 15u;
    for (uint32_t index = 0; index < groups; ++index) {
        const uint32_t smr = read(kSmmuBase + 0x800u + 4u * index);
        if (!(smr & 0x80000000u)) continue;
        ++found.valid;
        const uint32_t s2cr = read(kSmmuBase + 0xc00u + 4u * index);
        const uint32_t bank = s2cr & 255u;
        if (smr != (0x80000000u | kStream)) {
            if (!((smr ^ kStream) & 0x7fffu & ~(smr >> 16))) return false;
            if (((s2cr >> 16) & 3u) == 0) {
                if (bank >= banks) return false;
                routed[bank] = true;
            }
            continue;
        }
        if (found.smr) return false;
        if (bank >= banks) return false;
        const uintptr_t cb = kSmmuBase + (uintptr_t(pages) + bank) * 4096u;
        const uint32_t cbar = read(kSmmuBase + 0x1000u + 4u * bank);
        const uint32_t cba2r = read(kSmmuBase + 0x1800u + 4u * bank);
        const uint32_t sctlr = read(cb);
        if ((s2cr & ~0xffu) || ((cbar >> 16) & 3u) != 1 || !(cba2r & 1u) ||
            (sctlr & 1u) || (read(cb + 0x58) & kFaults) || (read(cb + 0x7f4) & 1u))
            return false;
        found.slot = index;
        found.bank = bank;
        found.smr = smr;
        found.s2cr = s2cr;
        found.cbar = cbar;
        found.cba2r = cba2r;
        found.sctlr = sctlr;
    }
    if (!found.smr || routed[found.bank]) return false;
    // Use an unclaimed 8-bit ASID for the non-global display translations.
    bool taken[256]{};
    for (uint32_t bank = 0; bank < banks; ++bank) {
        const uint64_t cb = kSmmuBase + (pages + bank) * 4096u;
        if (!routed[bank] && !(read(cb) & 1u)) continue;
        taken[(read(cb + 0x24) >> 16) & 255u] = true;
        taken[(read(cb + 0x2c) >> 16) & 255u] = true;
    }
    for (uint32_t id = 1; id < 256; ++id) {
        if (!taken[id]) { found.asid = id; break; }
    }
    if (!found.asid) return false;
    out = found;
    return true;
}

inline bool buildTables(uint64_t *tables, size_t bytes, uint64_t tablePhysical,
                        uint64_t leafAttributes, uint32_t inputBits)
{
    if (!tables || bytes < kTableBytes || !tablePhysical || (tablePhysical & 0xfffu) ||
        inputBits < 32 || inputBits > 48 || tablePhysical > (1ull << inputBits) - kTableBytes)
        return false;
    for (size_t index = 0; index < kTableBytes / sizeof(uint64_t); ++index) tables[index] = 0;
    // T0SZ=32 starts the 4 KiB walk at L1. Each used L1 entry has a separate L2.
    tables[kWindow >> 30] = (tablePhysical + 4096u) | 3ull;
    for (uint32_t table = 0; table < kSlots * kSlotTables; ++table)
        tables[512 + (kWindow >> 21) + table] = (tablePhysical + (2ull + table) * 4096ull) | 3ull;
    tables[kSplash >> 30] = (tablePhysical + kSplashL2 * 4096u) | 3ull;
    uint64_t *splash = tables + kSplashL2 * 512u;
    for (uint32_t table = 0; table < kSplashTables; ++table)
        splash[((kSplash >> 21) & 511u) + table] =
            (tablePhysical + (kSplashL2 + 1u + table) * 4096u) | 3ull;
    for (uint32_t pa = kSplash; pa < kSplashEnd; pa += 4096u)
        splash[512 + ((pa - (kSplash & ~0x1fffffu)) >> 12)] = pa | leafAttributes | 3ull;
    return true;
}

inline uint64_t *slotTable(uint64_t *tables, uint32_t slot)
{
    return tables && slot < kSlots ? tables + 1024 + size_t(slot) * kSlotTables * 512 : nullptr;
}

inline bool fillSlot(uint64_t *tables, uint32_t slot, const uint64_t *pages, uint32_t count,
                     uint64_t leafAttributes, uint32_t inputBits = 48)
{
    if (!tables || slot >= kSlots || count > kSlotBytes / 4096u || (count && !pages) ||
        inputBits < 32u || inputBits > 48u)
        return false;
    const uint64_t limit = (1ull << inputBits) - 1ull;
    for (uint32_t index = 0; index < count; ++index)
        if (!pages[index] || (pages[index] & 0xfffu) || pages[index] > limit - 0xfffull) return false;
    uint64_t *table = slotTable(tables, slot);
    if (!table) return false;
    for (uint32_t index = 0; index < kSlotTables * 512u; ++index)
        table[index] = index < count ? (pages[index] | leafAttributes | 3ull) : 0ull;
    return true;
}

} // namespace nx769j_dpu_smmu
