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

// NX live Android FDT 3665d7f18758: non-secure SDE uses SID 0x1c00,
// mask 0x2. Bit 0 must remain significant to exclude secure SID 0x1c01.
// Keep the older single-SID handoff. Reject split or overlapping entries.
constexpr uint16_t kStreamMask = 0x2;
constexpr uint32_t kExactSmr = 0x80000000u | kStream;
constexpr uint32_t kPairedSmr = kExactSmr | (uint32_t(kStreamMask) << 16);

constexpr bool matchesSid(uint32_t smr, uint16_t sid)
{
    return (smr & 0x80000000u) && !((smr ^ sid) & 0x7fffu & ~(smr >> 16));
}
static_assert(matchesSid(kPairedSmr,0x1c00) && matchesSid(kPairedSmr,0x1c02) &&
              !matchesSid(kPairedSmr,0x1c01) && !matchesSid(kPairedSmr,0x1c03));

// Only non-address control and routing words may enter a refusal record.
// A missing slot or peer is UINT32_MAX. Never log TTBRs, ASIDs or fault VAs.
struct Inspection {
    const char *reason = "lock";
    uint32_t cr0 = 0, id0 = 0, id1 = 0, id2 = 0, seen = 0;
    uint32_t slot = UINT32_MAX, smr = 0, s2cr = 0;
    uint32_t peer = UINT32_MAX, peerSmr = 0, peerRoute = 0;
    uint32_t cbar = 0, cba2r = 0, sctlr = 0, fsr = 0, tlb = 0;
};

template <class Read>
bool inspect(Read &read, Probe &out, Inspection *report = nullptr)
{
    Inspection trace{};
    const auto finish = [&](const char *why) {
        trace.reason = why;
        if (report) *report = trace;
        return !why;
    };
    const uint32_t id0 = trace.id0 = read(kSmmuBase + 0x20);
    const uint32_t id1 = trace.id1 = read(kSmmuBase + 0x24);
    const uint32_t id2 = trace.id2 = read(kSmmuBase + 0x28);
    const uint32_t banks = id1 & 255u;
    const uint32_t pages = 1u << (((id1 >> 28) & 7u) + 1);
    const uint32_t inputBits = minimumAddressBits(id2);
    trace.cr0 = read(kSmmuBase);
    if (trace.cr0 & 0x9u) return finish("cr0");
    if (!(id0 & (1u << 30)) || !(id0 & (1u << 27))) return finish("stage1");
    if (!(id2 & (1u << 12)) || (id1 & (1u << 31))) return finish("granule");
    if (!banks || banks > 128 || (uint64_t(pages) + banks) * 4096u > kSmmuBytes)
        return finish("banks");
    if (!inputBits || uint64_t(kWindow) + uint64_t(kSlots) * kSlotBytes > (1ull << inputBits))
        return finish("width");

    const uint32_t groups = id0 & 255u;
    if (!groups || groups > 128) return finish("groups");
    uint8_t routed[128]{}; // First translation route for each bank, plus one.
    Probe found{};
    found.groups = groups;
    found.banks = banks;
    found.pages = pages;
    found.inputBits = inputBits;
    // S1 outputs an IPA (IDR2.IAS). Bound every physical extent by both
    // IAS and OAS via minimumAddressBits above.
    found.paSize = id2 & 15u;
    for (uint32_t index = 0; index < groups; ++index) {
        const uint32_t smr = read(kSmmuBase + 0x800u + 4u * index);
        if (!(smr & 0x80000000u)) continue;
        trace.seen = ++found.valid;
        const uint32_t s2cr = read(kSmmuBase + 0xc00u + 4u * index);
        const uint32_t bank = s2cr & 255u;
        const bool allowed = smr == kExactSmr || smr == kPairedSmr;
        if (!allowed || found.smr) {
            const bool overlap = matchesSid(smr, kStream) || matchesSid(smr, kStream | kStreamMask);
            const bool translated = ((s2cr >> 16) & 3u) == 0;
            if (overlap || (translated && bank >= banks) || s2cr == UINT32_MAX) {
                trace.peer = index;
                trace.peerSmr = smr;
                trace.peerRoute = s2cr;
                return finish(allowed ? "duplicate" : overlap ? "overlap" : "foreign-route");
            }
            if (translated && !routed[bank]) routed[bank] = uint8_t(index + 1);
            continue;
        }
        trace.slot = index;
        trace.smr = smr;
        trace.s2cr = s2cr;
        if (bank >= banks) return finish("bank");
        if (s2cr & ~0xffu) return finish("route");
        const uintptr_t cb = kSmmuBase + (uintptr_t(pages) + bank) * 4096u;
        found.cbar = trace.cbar = read(kSmmuBase + 0x1000u + 4u * bank);
        found.cba2r = trace.cba2r = read(kSmmuBase + 0x1800u + 4u * bank);
        found.sctlr = trace.sctlr = read(cb);
        if (((found.cbar >> 16) & 3u) != 1) return finish("cbar");
        if (!(found.cba2r & 1u) || found.cba2r == UINT32_MAX) return finish("cba2r");
        if (found.sctlr & 1u) return finish("enabled");
        trace.fsr = read(cb + 0x58);
        if (trace.fsr & kFaults) return finish("fault");
        trace.tlb = read(cb + 0x7f4);
        if (trace.tlb & 1u) return finish("tlb");
        found.slot = index;
        found.bank = bank;
        found.smr = smr;
        found.s2cr = s2cr;
    }
    if (!found.smr) return finish("no-route");
    if (routed[found.bank]) {
        trace.peer = routed[found.bank] - 1u;
        trace.peerSmr = read(kSmmuBase + 0x800u + 4u * trace.peer);
        trace.peerRoute = read(kSmmuBase + 0xc00u + 4u * trace.peer);
        return finish("shared");
    }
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
    if (!found.asid) return finish("asid");
    out = found;
    return finish(nullptr);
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
