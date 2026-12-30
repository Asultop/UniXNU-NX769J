// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

// Published under nx_disk_lock. The accessor reads a single snapshot
// without taking locks, touching MMIO or initiating I/O.
enum nx_ufs_shutdown_flag {
    NX_UFS_ADMITTED         = 0x0001,
    NX_UFS_HFSX             = 0x0002,
    NX_UFS_SHADOW           = 0x0004,
    NX_UFS_PHYSICAL         = 0x0008,
    NX_UFS_WRITE_SEEN       = 0x0010,
    NX_UFS_TRANSFER_ERROR   = 0x0020,
    NX_UFS_SYNC_OK          = 0x0040, // Explicit sync since the last Data write.
    NX_UFS_SYNC_ERROR       = 0x0080,
    NX_UFS_HW_ERROR         = 0x0100,
    NX_UFS_DRAIN_DONE       = 0x0200,
    NX_UFS_DRAIN_OK         = 0x0400, // Existing driver quiesce result.
    NX_UFS_IDLE             = 0x0800, // Ready controller and no pending requests at drain.
    NX_UFS_PERSIST_ELIGIBLE = 0x1000, // Transport prerequisite for a separate persistence check.
    NX_UFS_SESSION_ERROR    = 0x2000,
};

// PERSIST_ELIGIBLE does not cover VFS writeback, a clean unmount,
// recovery after power loss or the contents seen on a later boot.
#ifdef __cplusplus
extern "C" {
#endif
uint32_t nx769j_ufs_shutdown_state(void);
#ifdef __cplusplus
}
#endif
