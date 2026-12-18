// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "../baseband/Nx769jMpssLink.h"

namespace nx_mpss {
// The platform owns the physical resources and the XNU loader owns PAS.
// Every phase belongs to the same cold AP/MPSS generation.
enum class Request {
    // Reserve both image ranges, the low metadata pages, SCM and crypto DDR.
    // The platform must exclude other PAS users for this peripheral.
    Reserve,
    // After staging the DTB, assign DSM1, DSM2 and QLink to MSS_MSA,
    // raise rproc bandwidth, signal AOP, and establish XO, CX and MSS.
    Power,
    // Confirm the remote stop handshake before a live PAS shutdown.
    Stop,
    // The AP may drop crypto bandwidth only after the fresh Ready edge.
    Ready,
    // Retire modem proxy resources on a separate current-boot handover.
    Handover
};
struct Owner {
    nx769j_mpss_io edge;
    unsigned family;
    // Synchronous. A refusal must leave the resources recoverable through
    // shutdown. No platform callback can substitute a successful PAS reply.
    bool (*request)(void *, Request, const nx769j_baseband_contract *, uint64_t metadata);
    // Release after PAS shutdown or a clean early refusal. An uncertain
    // secure operation pins the grant instead of calling this callback.
    bool (*shutdown)(void *);
};

// A platform with no external GLINK driver can delegate the AP endpoint
// to the board. Pin AP/MPSS, TCSR mutex 3 and IPCC client 2 from install
// through shutdown. owns() must not sleep, including inside TCSR.
struct Platform {
    void *context;
    uint64_t generation;
    unsigned family;
    bool (*owns)(void *, uint64_t);
    bool (*request)(void *, Request, const nx769j_baseband_contract *, uint64_t);
    bool (*shutdown)(void *);
};

// Register before the root publisher starts the single modem worker.
bool install(const Owner &owner);
bool install(const Platform &platform);
bool requested();
void start();
} // namespace nx_mpss
