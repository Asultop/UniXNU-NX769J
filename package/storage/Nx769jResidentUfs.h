// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "Nx769jOwnerDisk.h"
#include "Nx769jHfsWindow.h"
#include "../drivers/Nx769jResident.h"

namespace nx_ufs {
constexpr uint64_t RootLimit = NX_HFS_FIRST - NX_UNIXNU_FIRST - 1024;
static_assert(NX_HFS_FIRST == NX_UNIXNU_FIRST + 16*262144ULL &&
              NX_HFS_FIRST + NX_HFS_ORIGINAL_BLOCKS + 262144ULL == nx_owner::First,
              "Resident HFSX and the APFS guard must fit");
static_assert(NX_HFS_FIRST + NX_HFS_GROWN_BLOCKS == NX_UNIXNU_FIRST + NX_UNIXNU_BLOCKS &&
              NX_HFS_FIRST + NX_HFS_GROWN_BLOCKS == 124002048ULL, "HFSX exclusive end");
static_assert(nx_owner::First + nx_owner::Blocks <= NX_UNIXNU_FIRST + NX_UNIXNU_BLOCKS,
              "OwnerData must fit inside unixnu");
static_assert(nx_owner::Chunk == NX_READ_BLOCKS && nx_owner::Page == NX_BLOCK_BYTES, "transfer ABI");

// The host is serialized. A write grant lasts for just one synchronous command,
// including retries for BUSY and TASK SET FULL.
struct Policy {
    uint64_t rootBlocks, writeLba;
    unsigned writeCount;
    bool probeData, writable, failed, hfs;

    uint64_t first() const { return hfs ? NX_HFS_FIRST : nx_owner::First; }
    uint64_t blocks() const { return hfs ? NX_HFS_MEDIA_BLOCKS : nx_owner::Blocks; }
    bool range(uint64_t relative, unsigned n) const {
#ifdef NX769J_HFS_16G
        if (!hfs) return false; // No second APFS view of the grown container.
#endif
        return probeData && rootBlocks && rootBlocks <= RootLimit && relative < blocks() &&
            n && n <= nx_owner::Chunk && n <= blocks()-relative;
    }

    bool grant(uint64_t relative, unsigned n) {
        if (!writable || failed || writeCount || !range(relative,n)) return false;
        writeLba = first() + relative;
        writeCount = n;
        return true;
    }
    void finish(bool ok) {
        writeLba = writeCount = 0;
        if (!ok) failed = true;
    }
    bool allows(const uint8_t *u, unsigned direction, unsigned bytes, unsigned tag) const {
        if (!u || tag > 255) return false;
        uint8_t expected[32] = {};
        if (u[0] == 0 || u[0] == 0x16) {
            if (direction || bytes || rootBlocks) return false;
            expected[3] = 1;
            if (u[0]) {
                expected[0] = 0x16;
                expected[5] = 1;
                expected[12] = 3;
                expected[13] = 2;
            }
        } else {
            expected[0] = 1;
            expected[3] = uint8_t(tag);
            if (!direction) {
                if (bytes || rootBlocks) return false;
                if (u[16] == 0x1b) {
                    expected[2] = 0xd0;
                    expected[16] = 0x1b;
                    expected[20] = 0x10;
                }
            } else {
                const uint64_t lba = uint64_t(u[18])<<24 | uint64_t(u[19])<<16 |
                                     uint64_t(u[20])<<8 | u[21];
                const unsigned n = u[24];
                if (!n || n > NX_READ_BLOCKS || bytes != n * NX_BLOCK_BYTES) return false;
                if (direction == 2) {
                    const bool gpt = (lba == 1 || lba == 2) && n == 1;
                    const bool root = lba >= NX_UNIXNU_FIRST &&
                        lba + n <= NX_UNIXNU_FIRST + (rootBlocks ? rootBlocks : 1);
                    // The 16 GiB RAM disk must never expose the old APFS
                    // contents, even to a direct transport request.
                    const bool data = !failed && lba >= first() && range(lba-first(),n) &&
                        (!hfs || lba + n <= NX_HFS_FIRST + NX_HFS_BLOCKS);
                    if (!gpt && !root && !data) return false;
                    expected[1] = 0x40;
                    expected[16] = 0x28;
                } else {
#if defined(NX769J_HFS_SHADOW)
                    return false;
#else
                    if (direction != 1 || !writable || failed || n != writeCount ||
                        lba != writeLba || lba < first() ||
                        !range(lba-first(),n)) return false;
                    expected[1] = 0x20;
                    expected[16] = 0x2a;
                    expected[17] = 8; // FUA
#endif
                }
                for (unsigned i=0;i<4;++i) {
                    expected[12+i] = uint8_t(bytes >> (24-8*i));
                    expected[18+i] = u[18+i];
                }
                expected[24] = uint8_t(n);
            }
        }
        for (unsigned i=0;i<32;++i) if (u[i] != expected[i]) return false;
        return true;
    }
};
}
