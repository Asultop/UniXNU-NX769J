// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jHfsRam.h"
extern "C" int native_ufs_part_read(uint32_t, uint64_t, uint32_t, void *);
static nx_shadow::Disk nxShadow;
static uint8_t *nxBounce;
static int32_t nxBudget = -1;
static dev_t nxShadowDevice = NODEV;
extern "C" int32_t nx769j_hfs_shadow_budget(void) {
    return __atomic_load_n(&nxBudget, __ATOMIC_ACQUIRE);
}
extern "C" dev_t nx769j_resident_device(unsigned i) {
    return i == 2 ? __atomic_load_n(&nxShadowDevice, __ATOMIC_ACQUIRE) : NODEV;
}
static void nxPublishBudget() {
    __atomic_store_n(&nxBudget, nxShadow.failed ? -1 : int32_t(nxShadow.availableBlocks()), __ATOMIC_RELEASE);
}
static bool nxStartShadow(uint8_t hash[32]) {
    if (nxBounce || nxShadow.failed) return false;
    nxBounce = static_cast<uint8_t *>(IOMallocData(32 * 4096));
    if (!nxBounce) return false;
    nx_hfs::Journal journal{};
    auto read = [](uint64_t b, uint8_t *p) {
        return nx_hfs_ram::lower(native_ufs_part_read,b,1,p);
    };
    const char *error = nx_hfs::checkJournal(read,nxBounce,32*4096,0x145e1624,0x85db3cbd,journal);
    if (error || journal.dirty || !nxShadow.init() || !nxShadow.prime(journal)) {
        printf("NX769J HFSX admission failed %s dirty=%u\n", error ? error : "shadow", unsigned(journal.dirty));
        nxShadow.destroy();
        IOFreeData(nxBounce,32*4096);
        nxBounce = nullptr;
        return false;
    }
    SHA256_CTX ctx;
    SHA256_Init(&ctx);
    SHA256_Update(&ctx,nxBounce,8192);
    SHA256_Final(hash,&ctx);
    nxPublishBudget();
    printf("NX769J HFSX 16GiB lower=read-only shadow=1GiB\n");
    return true;
}
