// SPDX-License-Identifier: BSD-2-Clause-Patent
// PMK8550 SDAM log layout from Qualcomm pmic-pon-log.c. See docs/PMIC-ARBITER.md.
#pragma once
#include <stdint.h>

namespace nx769j_pon {
constexpr unsigned kFirst = 0x4b, kLast = 0xbf, kBankSize = kLast - kFirst + 1;
constexpr unsigned kMaxBanks = 2;
enum Status { Ok, ReadFailed, Invalid, Changed };
struct History {
    unsigned banks, end, count;
    uint32_t entries[kBankSize * kMaxBanks / 4];
};

template<class Read>
Status snapshot(Read readByte, History &h)
{
    h.count = 0;
    uint8_t countMinusOne, pointer, bank;
    if (!readByte(0, 0x45, &countMinusOne) || !readByte(0, 0x46, &pointer) ||
        !readByte(0, 0x47, &bank)) return ReadFailed;
    if (countMinusOne >= kMaxBanks || bank > countMinusOne ||
        pointer < kFirst || pointer > kLast) return Invalid;
    h.banks = countMinusOne + 1;
    h.end = bank * kBankSize + pointer - kFirst;
    const unsigned bytes = h.banks * kBankSize, count = bytes / 4;
    // Each bank holds 117 bytes. Start at the oldest *complete* entry.
    unsigned offset = (h.end + bytes - count * 4) % bytes;
    for (unsigned i = 0; i < count; ++i) {
        uint32_t word = 0;
        for (unsigned j = 0; j < 4; ++j) {
            uint8_t v;
            if (!readByte(offset / kBankSize, kFirst + offset % kBankSize, &v)) return ReadFailed;
            word = (word << 8) | v;
            offset = (offset + 1) % bytes;
        }
        h.entries[i] = word;
    }
    uint8_t n, p, b;
    if (!readByte(0, 0x45, &n) || !readByte(0, 0x46, &p) || !readByte(0, 0x47, &b)) return ReadFailed;
    if (n != countMinusOne || p != pointer || b != bank) return Changed;
    h.count = count;
    return Ok;
}
} // namespace nx769j_pon
