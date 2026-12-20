// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

#include "Nx769jBaseband.h"
#include "../battery/adsp/FatVolume.h"

#ifdef __cplusplus
extern "C" {
#endif

// One private, non-executable buffer covering the relative MPSS, modem DTB
// and IPA firmware offsets. Never pass a mapping of the physical reservations.
#define NX769J_MPSS_STAGE_BYTES 0x0f49a000u

enum nx769j_mpss_image { NxMpssIpa, NxMpssDtb, NxMpssModem, NxMpssCount };
enum nx769j_mpss_result {
    NxMpssOk, NxMpssInput, NxMpssDirectory, NxMpssRead, NxMpssFamily,
    NxMpssFormat, NxMpssLayout, NxMpssMetadata, NxMpssDigest
};

struct nx769j_mpss_source {
    FatVolume *fat;
    int (*open)(FatVolume *, const char *, FatFile *);
    int (*read_run)(FatVolume *, FatFile *, void *, size_t, size_t *);
    bool (*sha384)(const void *, size_t, uint8_t digest[48]);
};

struct nx769j_mpss_workspace {
    uint8_t run[65536]; // Keep the workspace off the kernel stack.
    uint8_t mdt[NxMpssCount][8140];
    uint32_t mdt_bytes[NxMpssCount];
    uint32_t image, program, copied, bss, loads, runs;
    uint32_t family; // Only published on success. 1 = Official, 2 = HyperOS4.
};

// Requires an already mounted, authorized volume and separate private buffers.
// Verify only the three pinned MDT files. This does not authorize a launch.
enum nx769j_mpss_result nx769j_mpss_inventory(const struct nx769j_mpss_source *source,
    struct nx769j_mpss_workspace *work);

// Stages split firmware only. No PAS, SMEM, physical or storage writes.
enum nx769j_mpss_result nx769j_mpss_stage(const struct nx769j_mpss_source *source,
    struct nx769j_mpss_workspace *work, uint8_t *memory, size_t capacity);

struct nx769j_mpss_sample {
    uint32_t partition, input, slot, features, flags, slave;
    uint32_t rx_pending, tx_pending;
    bool ready_edge, rings_valid, ipcrtr_open_pending;
};

// Start with a zero sample. Read returns 1 on success for an aligned offset
// relative to SMEM. Only the partition table, AP/MPSS metadata, slave state,
// descriptor and a pending OPEN at the RX tail are inspected.
typedef int (*nx769j_smem_read32)(void *, uint32_t, uint32_t *);
bool nx769j_mpss_observe(nx769j_smem_read32 read, void *context,
    struct nx769j_mpss_sample *state);

#ifdef __cplusplus
}
#endif
