// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>
#include <string.h>

// 24A446 test fixture, LUN 0 only. Keep the 20F66 overlay and the entire
// tail behind it out of range, even if the current root image changes.
namespace nx_data {
constexpr uint32_t First = 120856320, Pages = 262144, Blocks = 1 + 8 + Pages;
constexpr unsigned Run = 32, Page = 4096;
static_assert(First == 115613440 + 20 * 262144 && First + Blocks < 122691295, "Data isolation");
static constexpr uint8_t Seed[32] = {
    0xe8,0x17,0xef,0x4e,0xae,0x1f,0x18,0xd8,0xce,0xde,0x99,0x4e,0xbf,0xf9,0x62,0xd0,
    0x65,0x34,0xf6,0x74,0x81,0xdc,0x08,0x84,0x75,0x40,0x7e,0x87,0xb1,0x13,0x33,0x74
};
inline bool range(uint64_t offset, unsigned count) {
    return offset < Blocks && count && count <= Run && count <= Blocks - offset;
}
// Construct the exact FUA command again at the doorbell, not just its LBA.
struct Grant {
    uint32_t offset, count;
    void command(uint8_t *cdb) const {
        const uint32_t lba = First + offset;
        const uint8_t bytes[10] = {0x2a, 8, uint8_t(lba >> 24), uint8_t(lba >> 16),
            uint8_t(lba >> 8), uint8_t(lba), 0, 0, uint8_t(count), 0};
        memcpy(cdb, bytes, sizeof(bytes));
    }
    bool allows(const uint8_t *u, unsigned dir, uint32_t bytes, unsigned slot) const {
        if (slot || dir != 1 || !range(offset, count) || bytes != count * Page || (!offset && count != 1)) return false;
        uint8_t expected[32] = {1, 0x20};
        expected[13] = uint8_t(bytes >> 16);
        expected[14] = uint8_t(bytes >> 8);
        command(expected + 16);
        return !memcmp(u, expected, sizeof(expected));
    }
};
} // namespace nx_data
