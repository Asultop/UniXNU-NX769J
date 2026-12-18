// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "Nx769jMpssLink.h"

struct mpss_snapshot {
    struct nx769j_mpss_rings rings;
    uint32_t tx_tail, tx_head, rx_tail, rx_head;
    // Stable uncached allocation boundary captured before PAS. A missing
    // item can become live only through a new allocation in this partition.
    uint32_t partition, bytes, hosts, line, uncached, cached;
};

bool nx769j_mpss_snapshot(nx769j_smem_read32 read, void *context,
    struct nx769j_mpss_sample *state, struct mpss_snapshot *snapshot,
    const struct mpss_snapshot *prior);
