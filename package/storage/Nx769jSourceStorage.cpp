// SPDX-License-Identifier: BSD-2-Clause-Patent
// Enter the verified ShengUfs source runtime for the NX769J 24A446 root.
// The original bsd_init symbol stays native_source_storage_start (see the
// offline-owner patches); the adapter in Nx769jRootMedia.h performs the
// SourceStorage.cpp start-up order with the board policy checks.
#include "Nx769jRootMedia.h"

// NativeUfs calls this from the verification path. Keep it safe before IOKit starts.
static uint64_t verifiedRootPolls;
extern "C" void boot_progress_poll(void)
{
    __atomic_fetch_add(&verifiedRootPolls, 1, __ATOMIC_RELAXED);
}

extern "C" uint64_t nx769j_verified_root_polls(void)
{
    return __atomic_load_n(&verifiedRootPolls, __ATOMIC_RELAXED);
}

static bool attempted;

extern "C" void native_source_storage_start(void)
{
    uint32_t enabled = 0;
    if (!PE_parse_boot_argn("nx769j-ufs-ro", &enabled, sizeof(enabled)) || enabled != 1 || attempted) return;
    attempted = true;
    printf("NX769J SourceStorage: begin\n");
    nxStartRootMedia();
}
