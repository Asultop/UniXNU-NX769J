// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "Nx769jMpss.h"

#ifdef __cplusplus
extern "C" {
#endif

// SMEM-relative offsets and byte sizes from the AP/MPSS partition.
struct nx769j_mpss_rings {
    uint32_t descriptor, tx, tx_size, rx, rx_size;
};

// Optional read-only RAM image and distinct coherent AP/MPSS exchange window.
// Pin the immutable grant and image until link_stop. live() must validate the
// complete grant, RAM provenance, exclusive mapping and boot generation. Each
// success guarantees the mapping through the current poll. No storage backend.
enum nx769j_rmtfs_file { NxRmtfsFs1 = 1, NxRmtfsFs2, NxRmtfsFsg, NxRmtfsFsc };
struct nx769j_rmtfs_grant {
    enum nx769j_rmtfs_file file;
    const uint8_t *image;
    uint8_t *window;
    uint32_t image_bytes, window_bytes, physical;
    int (*live)(void *, uint64_t, const struct nx769j_rmtfs_grant *);
};

// The owner supplies a fresh generation for one authenticated boot. owns()
// must confirm exclusive AP/MPSS and IPCC 2/0 ownership and independently
// validate the rings when non-null. Keep mappings pinned through each call.
// All accessors return 1 for success. write32 and kick must also enforce
// the grant at the point of access. Use coherent or uncached mappings.
struct nx769j_mpss_io {
    void *context;
    uint64_t generation;
    int (*owns)(void *, uint64_t, const struct nx769j_mpss_rings *);
    nx769j_smem_read32 read32;
    int (*write32)(void *, uint32_t offset, uint32_t value);
    int (*kick)(void *, uint32_t client, uint32_t signal);
    const struct nx769j_rmtfs_grant *rmtfs;
};

struct nx769j_mpss_status {
    bool ready, channel, dms, mode_valid, power_valid, handover;
    uint8_t mode, power_flags, battery_level;
    uint32_t node, port, version, instance;
    uint32_t received, transmitted, replies, rejected, timeouts;
    uint64_t mode_ms, power_ms;
    bool pd_mapper, rmtfs;
    uint32_t pd_queries, rmtfs_requests, service_errors;
};

// One serialized worker, outside interrupt context. Positive errno on
// failure. start samples a clean Ready-low baseline. poll uses monotonic
// milliseconds and invalidates the link on transport failure. stop only
// discards local state. The platform owns reset and grant revocation.
int nx769j_mpss_link_start(const struct nx769j_mpss_io *io);
int nx769j_mpss_link_poll(uint64_t now_ms, struct nx769j_mpss_status *status);
void nx769j_mpss_link_stop(void);

#ifdef __cplusplus
}
#endif
