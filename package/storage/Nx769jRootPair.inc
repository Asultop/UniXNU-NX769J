// SPDX-License-Identifier: BSD-2-Clause-Patent
// Resident holds nx_disk_lock through both completions. Use only the
// catalog transport's private DMA pages and its original READ(10) checks.
#if !defined(NX769J_UFS_ROOT_PAIR) || NX769J_UFS_ROOT_PAIR != 1
#error "Unexpected root pair selection"
#endif
namespace {
static_assert(NX_READ_BLOCKS==32 && NX_BLOCK_BYTES==4096 &&
              kDataMax==NX_READ_BLOCKS*NX_BLOCK_BYTES, "root command size");

// Slots 0 and 1 live in region A in both supported layouts. Reserve both
// under the slot lock in one operation. The last slot belongs to panic I/O.
static bool nx_pair_reserve(const UfsSlot (&slots)[2])
{
    if (gSlotCount<3 || gSlotCount>kSlots || !gSlotLock || gHostPanic || gZeroCopy ||
        !gHost.virt || !gHost.phys || gHost.dmaBytes<ufsSlotDataOffset(1)+kDataMax ||
        __atomic_load_n(&gOutstanding,__ATOMIC_ACQUIRE)) return false;
    for (unsigned i=0;i<2;++i) {
        const auto &s=slots[i];
        const unsigned entry=gListUncached ? i : ufsSlotEntry(i);
        if (s.index!=i || s.entry!=entry || s.bit!=(1u<<entry) || gEntrySlot[entry]!=int(i) ||
            !s.utrd || !slots[0].utrd || s.utrd!=slots[0].utrd+32*entry ||
            (!gListUncached && s.utrd!=gHost.virt+ufsSlotUtrdOffset(i)) ||
            s.ucd!=gHost.virt+ufsSlotUcdOffset(i) || s.data!=gHost.virt+ufsSlotDataOffset(i) ||
            s.ucdPhys!=gHost.phys+ufsSlotUcdOffset(i) || s.dataPhys!=gHost.phys+ufsSlotDataOffset(i))
            return false;
    }
    if (!IOLockTryLock(gSlotLock)) return false;
    const bool take=!gHostPanic && !gSlotWaitHead && (gSlotFree & 3u)==3u &&
        !__atomic_load_n(&gSlotsBusy,__ATOMIC_RELAXED);
    if (take) {
        gSlotFree &= ~3u;
        const auto busy=__atomic_add_fetch(&gSlotsBusy,2u,__ATOMIC_RELAXED);
        if (busy>gSlotsPeak) gSlotsPeak=busy;
    }
    IOLockUnlock(gSlotLock);
    return take;
}
}

// Only -1 permits the caller to retry on the single-command path. After
// the reservation there is no fallback, even on a partial issue failure.
extern "C" int nx769j_resident_ufs_read_pair(uint64_t block,void *first,void *second)
{
    if (!nx769j_owner_health() || !first || !second || block>=nxPolicy.rootBlocks ||
        2*NX_READ_BLOCKS>nxPolicy.rootBlocks-block || nxPolicy.rootBlocks>nx_ufs::RootLimit)
        return 1;
    const uintptr_t a=reinterpret_cast<uintptr_t>(first), b=reinterpret_cast<uintptr_t>(second);
    if ((a>b ? a-b : b-a)<kDataMax) return 1;
    const UfsSlot slots[2]={ufsSlot(0),ufsSlot(1)};
    static uint32_t pairs, declined;
    if (!nx_pair_reserve(slots)) {
        if (++declined==1)
            IOLog("NX769J ROOTPAIR serial slots=%u wc=%u\n",gSlotCount,unsigned(gListUncached));
        return -1;
    }
    uint32_t status[2]={0xffff,0xffff};
    uint64_t deadline[2]={};
    IOReturn result[2]={kIOReturnNotReady,kIOReturnNotReady};
    uint8_t cdb[2][10]={};
    unsigned issued=0;
    for (unsigned i=0;i<2;++i) {
        const uint64_t lba=NX_UNIXNU_FIRST+block+i*NX_READ_BLOCKS;
        gRootDiagnostic.lba=lba;
        cdb[i][0]=0x28;
        putBe32(cdb[i]+2,uint32_t(lba));
        cdb[i][8]=NX_READ_BLOCKS;
        __atomic_fetch_add(&gStagedCommands,1,__ATOMIC_RELAXED);
        result[i]=hostScsiIssue(slots[i],0,cdb[i],10,2,kDataMax,1000000,&deadline[i],&status[i]);
        if (result[i]!=kIOReturnSuccess) break;
        ++issued;
    }
    // Always collect every doorbell, including the surviving half of a
    // failed pair. hostAwait owns cache maintenance and timeout quarantine.
    for (unsigned i=0;i<issued;++i) {
        gRootDiagnostic.lba=NX_UNIXNU_FIRST+block+i*NX_READ_BLOCKS;
        result[i]=hostScsiAwait(slots[i],0,kDataMax,deadline[i],&status[i]);
    }
    bool ok=issued==2 && nx769j_owner_health() && !__atomic_load_n(&gOutstanding,__ATOMIC_ACQUIRE);
    // Do not spend the first command's busy budget if either original
    // completion already made the pair unusable. hostRetryable delays
    // and charges a retry, so consult it only for a real resubmission.
    for (unsigned i=0;i<2;++i) {
        if (result[i]!=kIOReturnSuccess &&
            !(result[i]==kIOReturnNotReady && (status[i]==0x08 || status[i]==0x28))) ok=false;
    }
    for (unsigned i=0;ok && i<2;++i) {
        gRootDiagnostic.lba=NX_UNIXNU_FIRST+block+i*NX_READ_BLOCKS;
        for (unsigned attempt=0;hostRetryable(result[i],status[i],attempt);++attempt) {
            result[i]=hostScsiDir(slots[i],0,cdb[i],10,2,kDataMax,1000000,&status[i]);
            if (!nx769j_owner_health()) break;
        }
        ok=result[i]==kIOReturnSuccess && nx769j_owner_health();
    }
    const uint32_t pending=__atomic_load_n(&gOutstanding,__ATOMIC_ACQUIRE);
    ok=ok && !pending;
    if (ok) {
        memcpy(first,slots[0].data,kDataMax);
        memcpy(second,slots[1].data,kDataMax);
        ++pairs;
    } else {
        nx_shutdown_note_locked(NX_UFS_TRANSFER_ERROR,NX_UFS_SYNC_OK);
    }
    for (unsigned i=0;i<2;++i)
        if (!(pending & slots[i].bit)) hostSlotGive(slots[i],true);
    if (!ok || pairs==1 || !(pairs%4096))
        IOLog("NX769J ROOTPAIR n=%u slots=%u wc=%u entries=%u/%u serial=%u issued=%u pending=%x ok=%u\n",
            pairs,gSlotCount,unsigned(gListUncached),slots[0].entry,slots[1].entry,
            declined,issued,pending,unsigned(ok));
    return ok ? 0 : 1;
}
