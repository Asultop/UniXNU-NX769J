// SPDX-License-Identifier: BSD-2-Clause-Patent
// One authenticated-root publisher, one slot, no LUN 4 media provider.
#pragma once
#include "../battery/adsp/HoujiFirmwareGpt.h"
#include "../battery/adsp/HoujiFirmwareReadPolicy.h"

namespace nx_modem {
constexpr uint32_t First = 4614, Blocks = 89600, EntryBytes = 96 * 128;
constexpr uint64_t Bytes = uint64_t(Blocks) * 4096;

constexpr uint32_t RunBlocks = 16, RunBytes = 4096 * RunBlocks;

// A command must match both the active phase and the exact request. A stale
// or modified LUN 4 request must not fall through to the LUN 0 root policy.
struct Request {
    unsigned phase;
    uint32_t lba, blocks;
    bool allowed(const uint8_t *u, unsigned direction, uint32_t bytes) const {
        if (phase == 1) {
            if (!((lba == 0 && !blocks) || (lba == 1 && blocks == 1) || (lba == 2 && blocks == 3)))
                return false;
        } else {
            if (phase != 2 && phase != 3) return false;
            if (!blocks || blocks > (phase == 3 ? RunBlocks : 1u) || lba < First ||
                lba - First >= Blocks || blocks > Blocks - (lba - First)) return false;
        }
        const HoujiFirmwareReadGrant grant = {phase == 1 ? 1u : 2u, First, Blocks};
        if (bytes != blocks * 4096 || !houjiUfsFirmwareCommandAllowed(u, 32, direction, bytes, grant))
            return false;
        const uint32_t actual = uint32_t(u[18]) << 24 | uint32_t(u[19]) << 16 | uint32_t(u[20]) << 8 | u[21];
        return actual == lba;
    }
};

inline bool partition(const uint8_t *header, const uint8_t *entries) {
    HoujiFirmwarePartition modem = {};
    return houji_fw_gpt_bytes(header, 4096) == EntryBytes && houji_fw_le64(header + 32) == 917503 &&
           houji_fw_le64(header + 40) == 6 && houji_fw_le64(header + 48) == 917498 &&
           houji_fw_gpt_partition(header, entries, EntryBytes, &modem) &&
           modem.first == First && modem.blocks == Blocks;
}
} // namespace nx_modem
