// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "../baseband/Nx769jMpssLink.h"

namespace nx_mpss {
// The boot owner must reserve each physical range, perform secure image
// authentication and retain exclusive AP/MPSS ownership. The private bytes
// are ordinary RAM. Neither the caller nor the link can assign DSM memory.
struct Owner {
    nx769j_mpss_io edge;
    unsigned family;
    // A synchronous consumer. Do not retain the image or metadata, or copy
    // the gaps between the three separately owned images.
    bool (*launch)(void *, const nx769j_mpss_workspace *, const uint8_t *, size_t);
    // Includes partial launch failure. False means the grant must stay
    // pinned and a second attempt is forbidden.
    bool (*shutdown)(void *);
};

// Register before the root publisher starts the single modem worker.
bool install(const Owner &owner);
bool requested();
void start();
} // namespace nx_mpss
