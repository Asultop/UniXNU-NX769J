// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "Nx769jHfsWindow.h"
#include "Nx769jOwnerDisk.h"
#include "Nx769jUfsShutdown.h"

namespace nx_prelink {
static_assert(NX_HFS_BLOCKS == 4194304 && NX_HFS_FIRST + NX_HFS_BLOCKS == 124002048 &&
              nx_owner::Page == 4096 && nx_owner::Chunk == 32, "NX769J 16 GiB Data only");

inline bool geometry(uint64_t first, uint64_t last, uint64_t imageBytes) {
    return first == 115613440 && last == 124002047 && imageBytes &&
        imageBytes <= (NX_HFS_FIRST - first - 1024) * nx_owner::Page;
}
inline bool range(uint64_t relative, uint64_t count) {
    return nx_owner::detail::inRange<NX_HFS_BLOCKS>(relative, count);
}
inline bool media(bool whole, bool writable, uint64_t bytes, uint64_t block, const char *name) {
    if (!whole || !writable || bytes != NX_HFS_BYTES || block != nx_owner::Page ||
        !name || name[0] != 'd' || name[1] != 'i' || name[2] != 's' || name[3] != 'k' ||
        !name[4]) return false;
    for (unsigned i = 4; name[i]; ++i)
        if (i >= 12 || name[i] < '0' || name[i] > '9') return false;
    return true;
}

// Check the actual WRITE(10) UPIU at hostIssue, including retries and split PRDs.
inline bool writeCommand(const uint8_t *p, uint32_t bytes) {
    if (!p || p[0] != 1 || p[1] != 0x20 || p[2] || p[16] != 0x2a || p[17] != 8 ||
        p[22] || p[25] || nx_hfs::be32(p + 12) != bytes) return false;
    const uint32_t lba = nx_hfs::be32(p + 18), n = uint32_t(p[23]) << 8 | p[24];
    return lba >= NX_HFS_FIRST && range(lba - NX_HFS_FIRST, n) && bytes == n * nx_owner::Page;
}

struct Status {
    static constexpr uint32_t required = NX_UFS_ADMITTED | NX_UFS_HFSX | NX_UFS_PHYSICAL;
    static constexpr uint32_t failed = NX_UFS_TRANSFER_ERROR | NX_UFS_SYNC_ERROR |
        NX_UFS_HW_ERROR | NX_UFS_SESSION_ERROR;
    uint32_t bits;
    bool active() const {
        return (bits & ~(NX_UFS_WRITE_SEEN | NX_UFS_SYNC_OK)) == required;
    }
    bool drained() const {
        constexpr uint32_t mask = required | NX_UFS_SYNC_OK | NX_UFS_IDLE | NX_UFS_DRAIN_DONE | NX_UFS_DRAIN_OK;
        return (bits & (mask | failed | NX_UFS_SHADOW)) == mask;
    }
    void update(uint32_t set, uint32_t clear = 0) {
        if (!(bits & NX_UFS_DRAIN_DONE)) bits = (bits & ~clear) | set;
    }
    void finish(bool idle, bool fault) {
        if (bits & NX_UFS_DRAIN_DONE) return;
        if (fault) update(NX_UFS_HW_ERROR, NX_UFS_SYNC_OK);
        if (!idle || fault || !active()) update(NX_UFS_SYNC_ERROR, NX_UFS_SYNC_OK);
        else update(NX_UFS_SYNC_OK | NX_UFS_IDLE | NX_UFS_DRAIN_OK);
        update(NX_UFS_DRAIN_DONE);
        if (drained() && (bits & NX_UFS_WRITE_SEEN)) bits |= NX_UFS_PERSIST_ELIGIBLE;
    }
};
}
