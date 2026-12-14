// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#ifdef NX769J_RAM_DATA
#include "Nx769jModemPolicy.h"
static nx_modem::Request nxFirmwareRequest;
#endif

// This development image is qualified against one 4096-byte LUN 0 layout.
// Refuse a different handset geometry before reading any partition contents.
static constexpr uint32_t kNxLastLba = 124002303;
static constexpr uint32_t kNxFirst = 115613440, kNxLast = 124002047;

static bool nxUfsReadRange(uint64_t lba, uint32_t blocks)
{
    if (lba == 1 || lba == 2 || lba == kNxFirst) return blocks == 1;
    if (lba <= kNxFirst || lba > kNxLast || !blocks || blocks > 32) return false;
    return blocks <= kNxLast - lba + 1;
}

// Check the completed request before each submission, including requests with
// no data phase. No general-purpose SCSI pass-through, RPMB or write UPIUs.
static bool nxUfsPermitted(const uint8_t *upiu, unsigned direction, uint32_t bytes)
{
#ifdef NX769J_RAM_DATA
    if (nxFirmwareRequest.phase) return nxFirmwareRequest.allowed(upiu, direction, bytes);
#endif
    if (upiu[10] || upiu[11]) return false;
    if (upiu[0] == 0) return !direction && !bytes && !upiu[2]; // NOP
    if (upiu[0] == 0x16) {
        return !direction && !bytes && !upiu[2] && upiu[5] == 1 &&
               upiu[12] == 3 && upiu[13] == 2 && !upiu[14] && !upiu[15]; // power mode
    }
    if (upiu[0] != 1) return false;
    const uint8_t *cdb = upiu + 16;
    if (direction == 0 && bytes == 0 && upiu[1] == 0) {
        if (cdb[0] == 0 && upiu[2] == 0) return true; // TEST UNIT READY
        return upiu[2] == 0xd0 && cdb[0] == 0x1b && !cdb[1] && !cdb[2] && !cdb[3] &&
               cdb[4] == 0x10 && !cdb[5]; // wake the device LU
    }
    if (direction != 2 || upiu[2] || upiu[1] != 0x40) return false;
    if (cdb[0] == 0x25) return bytes == 8; // READ CAPACITY(10)
    if (cdb[0] != 0x28) return false;
    uint32_t blocks = (unsigned(cdb[7]) << 8) | cdb[8];
    if (bytes != blocks * 4096) return false;
    uint32_t lba = uint32_t(cdb[2]) << 24 | uint32_t(cdb[3]) << 16 | uint32_t(cdb[4]) << 8 | cdb[5];
    return nxUfsReadRange(lba, blocks);
}
