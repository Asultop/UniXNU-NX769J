// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included in the pinned ShengUfs translation unit. Keep the generic store
// closed and grant writes exclusively to the inspected OwnerData container.
#include "Nx769jOwnerDisk.h"
namespace {
bool nxOwnerArmed;
}
extern "C" bool nx_owner_open(uint8_t *stage, const uint8_t *seed);
extern "C" bool nx_owner_io(uint64_t rel, uint32_t blocks, void *buffer, bool write);
extern "C" bool nx_owner_open(uint8_t *stage, const uint8_t *seed)
{
    if (nxOwnerArmed || !stage || !seed || !gStoreGeometry.valid || storeMode() || gLogOpen ||
        !nx_owner::geometry(gStoreGeometry.first, gStoreGeometry.last, gStoreGeometry.imageBytes) ||
        native_ufs_store_gpt_check() ||
        hostRead4k(0, nx_owner::First, 1, stage) != kIOReturnSuccess ||
        !nx_owner::container(stage, seed) ||
        !hostStoreOpen(nx_owner::First, nx_owner::Blocks)) return false;
    nxOwnerArmed = true;
    printf("NX769J OwnerData UFS first=120856320 blocks=1048576 fua=1 xid=%llu\n",
           (unsigned long long)(le32(stage+16) | (uint64_t(le32(stage+20)) << 32)));
    return true;
}
extern "C" bool nx_owner_io(uint64_t rel, uint32_t blocks, void *buffer, bool write)
{
    if (!nxOwnerArmed || !buffer || !nx_owner::range(rel, blocks)) return false;
    const auto lba = nx_owner::First + rel;
    return (write ? hostWrite4k(0, lba, blocks, buffer, true) :
                    hostRead4k(0, lba, blocks, buffer)) == kIOReturnSuccess;
}
