// SPDX-License-Identifier: BSD-2-Clause-Patent
// This resident FD contains no UFS or partition driver. Use one XNU owner.
// Data requests are serialized with verified reads by nx_disk_lock.
#include "../drivers/Nx769jResident.h"
#include "Nx769jUfsShutdown.h"
#if defined(NX769J_HFS_ALIGNED) && (NX769J_HFS_ALIGNED != 1 || !defined(NX769J_HFS_16G) || \
    defined(NX769J_HFS_SHADOW) || defined(NX769J_HFS_SHADOW_GROW) || defined(NX769J_HFS_SHADOW_PACK))
#error "Aligned transfers require physical 16 GiB HFSX"
#endif
static bool nxHostOnline, nxHostStarted;
static uint32_t nxHeaderCrc,nxEntriesCrc;
static uint8_t *nxStage;
static uint32_t nxShutdownState;
extern "C" __attribute__((used)) uint32_t nx769j_ufs_shutdown_state(void) {
    return __atomic_load_n(&nxShutdownState,__ATOMIC_ACQUIRE);
}
static void nx_shutdown_note_locked(uint32_t add, uint32_t clear=0) {
    uint32_t state=__atomic_load_n(&nxShutdownState,__ATOMIC_RELAXED);
    if (state&NX_UFS_DRAIN_DONE) return;
    if (gHost.poisoned) add|=NX_UFS_HW_ERROR;
    if (nxPolicy.failed) add|=NX_UFS_SESSION_ERROR;
    __atomic_store_n(&nxShutdownState,(state&~clear)|add,__ATOMIC_RELEASE);
}
static void nx_shutdown_admit_locked(void) {
    uint32_t state=NX_UFS_ADMITTED;
    if (nxPolicy.hfs) state|=NX_UFS_HFSX;
#ifdef NX769J_HFS_SHADOW
    if (nxPolicy.hfs && !nxPolicy.writable) state|=NX_UFS_SHADOW;
#else
    if (nxPolicy.writable) state|=NX_UFS_PHYSICAL;
#endif
    nx_shutdown_note_locked(state);
}
extern "C" int nx769j_owner_health(void) {
    return nxHostOnline && gHost.ready && !gHost.poisoned && !nxPolicy.failed && !nxPolicy.writeCount;
}
static bool nx_controller_idle_locked(bool *fatal=nullptr) {
    if (__atomic_load_n(&gOutstanding,__ATOMIC_ACQUIRE) || read32(gHost.hc,0x58)) return false;
    bool fault=(read32(gHost.hc,0x20)&kUfsFatalStatus)!=0;
    if (fatal) *fatal=fault;
    return !fault;
}
extern "C" int nx769j_resident_hfs_check(int (*active_locked)(void));
#if defined(NX769J_HFS_SHADOW)
#include "Nx769jHfsShadow.h"
static nx_shadow::Disk nxShadow;
// HFS queries this while holding its own locks. Never take nx_disk_lock
// from the query or expose the page table to the filesystem.
static int32_t nxShadowBudget=-1;
extern "C" int32_t nx769j_hfs_shadow_budget(void) {
    return __atomic_load_n(&nxShadowBudget,__ATOMIC_ACQUIRE);
}
static void nx_shadow_publish_locked(bool healthy) {
    const int32_t blocks=healthy ? int32_t(nxShadow.availableBlocks()) : -1;
    __atomic_store_n(&nxShadowBudget,blocks,__ATOMIC_RELEASE);
}
static bool nx_shadow_readable_locked(void) {
    return nxStage && nx769j_owner_health() && nxPolicy.hfs && nxPolicy.probeData &&
        !nxPolicy.writable && nxShadow.allocated_bytes && !nxShadow.failed;
}
static bool nx_shadow_active_locked(void) {
    return nx_shadow_readable_locked() && !nxShadow.frozen;
}
static int nx_shadow_idle_locked(void) {
    return nx_shadow_active_locked() && nx_controller_idle_locked();
}
// Only the mount path enters here. Transfers and flushes already own nx_disk_lock.
extern "C" int nx769j_hfs_shadow_active(void) {
    return nx769j_resident_hfs_check(nx_shadow_idle_locked);
}
#ifdef NX769J_HFS_SHADOW_GROW
extern "C" int nx769j_hfs_shadow_grow_ready(void) {
    return nx769j_hfs_shadow_active() && nx769j_hfs_shadow_budget()>0;
}
#endif
#else
// Link this entry point only with the physical transport. The callback runs
// under the strategy lock and returns before any vnode or journal operation.
static int nx_physical_idle_locked(void) {
    return nxStage && nx769j_owner_health() && nxPolicy.hfs && nxPolicy.probeData &&
        nxPolicy.writable && nx_controller_idle_locked();
}
extern "C" int nx769j_hfs_physical_active(void) {
    return nx769j_resident_hfs_check(nx_physical_idle_locked);
}
#ifdef NX769J_HFS_16G
extern "C" int nx769j_hfs_16g_active(void) {
    return nx769j_hfs_physical_active();
}
#endif
#endif
// Called by BSD under nx_disk_lock immediately after successful admission.
extern "C" uint64_t nx769j_owner_hfs_blocks(void) {
    return nxStage && nx769j_owner_health() && nxPolicy.hfs && nxPolicy.probeData ?
        nxPolicy.blocks() : 0;
}
static_assert(nx_owner::Chunk * nx_owner::Page <= kDataMax, "OwnerData staging capacity");

static void rootDiagnosticFailure(const char *why)
{
    IOLog("NX769J UFS stage=%s failure=%s\n",gRootDiagnostic.stage,why);
}

extern "C" int nx769j_resident_ufs_open(void)
{
    const char *why="unavailable";
    unsigned ro=0;
    if (nxHostStarted || !PE_parse_boot_argn("nx769j-ufs-ro",&ro,sizeof(ro)) || ro!=1) return 0;
    nxHostStarted=true;
    // A timed-out DMA must never retain a pointer to a freed caller page.
    gZeroCopy=false;
    IOLog("NX769J UFS XNU owner starting\n");
    if (!hostBringUp(&why)) { rootDiagnosticFailure(why);return 0; }
    auto *layout=static_cast<RootLayout *>(IOMallocData(sizeof(RootLayout)));
    if (!layout) return 0;
    bool valid=findRootLayout(layout,&why) && !layout->manifestStatus &&
        layout->userdataFirst==NX_UNIXNU_FIRST &&
        layout->userdataLast==NX_UNIXNU_FIRST+NX_UNIXNU_BLOCKS-1 &&
        layout->windows==2 && layout->objects==2 &&
        layout->imageBytes<=nx_ufs::RootLimit*NX_BLOCK_BYTES &&
        !(layout->imageBytes%NX_BLOCK_BYTES) &&
        nx_owner::geometry(layout->userdataFirst,layout->userdataLast,layout->imageBytes);
    if (valid) {
        nxHeaderCrc=layout->gptHeaderCrc;
        nxEntriesCrc=layout->gptEntriesCrc;
        nxPolicy.rootBlocks=layout->imageBytes/NX_BLOCK_BYTES;
    }
    IOFreeData(layout,sizeof(RootLayout));
    if (!valid) { rootDiagnosticFailure(why);return 0; }
    nxHostOnline=true;
    IOLog("NX769J UFS LUN0 unixnu geometry and manifest layout accepted\n");
    return 1;
}

#if defined(NX769J_UFS_ROOT_PAIR) && NX769J_UFS_ROOT_PAIR
#include "Nx769jRootPair.inc"
#endif

extern "C" int nx769j_resident_ufs_read(uint64_t block,unsigned count,void *dst)
{
    if (!nxHostOnline || !dst || !count || count>NX_READ_BLOCKS ||
        block>=nxPolicy.rootBlocks || count>nxPolicy.rootBlocks-block) return 0;
    IOReturn status=hostRead4k(0,NX_UNIXNU_FIRST+block,count,dst);
    if (status!=kIOReturnSuccess) {
        nx_shutdown_note_locked(NX_UFS_TRANSFER_ERROR,NX_UFS_SYNC_OK);
        IOLog("NX769J UFS read block=%llu count=%u status=%x poison=%u\n",
              (unsigned long long)block,count,unsigned(status),unsigned(gHost.poisoned));
        return 0;
    }
    return 1;
}

namespace {
struct OwnerTransfer {
    bool read(uint64_t block,uint32_t n,void *dst) {
#if defined(NX769J_HFS_SHADOW)
        if (nxPolicy.hfs) {
            return nx_shadow_readable_locked() && nxPolicy.range(block,n) &&
                nxShadow.read(block,n,dst,[](uint64_t b,uint32_t count,void *out) {
                    if (!nxPolicy.range(b,count)) return false;
#ifdef NX769J_HFS_SHADOW_GROW
                    // A clean run may cross the old alternate header.
                    // Fetch only its physical prefix. No DMA targets the tail.
                    const uint32_t media=b>=NX_HFS_BLOCKS ? 0 :
                        (count>NX_HFS_BLOCKS-b ? uint32_t(NX_HFS_BLOCKS-b) : count);
                    if (media && hostRead4k(0,NX_HFS_FIRST+b,media,out)!=kIOReturnSuccess) return false;
                    if (count>media) __builtin_memset(static_cast<uint8_t *>(out)+media*nx_owner::Page,
                        0,(count-media)*nx_owner::Page);
                    return true;
#else
                    return hostRead4k(0,NX_HFS_FIRST+b,count,out)==kIOReturnSuccess;
#endif
                });
        }
#endif
        return nxPolicy.range(block,n) &&
            hostRead4k(0,nxPolicy.first()+block,n,dst)==kIOReturnSuccess;
    }
    bool write(uint64_t block,uint32_t n,void *src) {
#if defined(NX769J_HFS_SHADOW)
        return nx_shadow_active_locked() && nxPolicy.range(block,n) &&
            nxShadow.write(block,n,src);
#else
        if (!nxPolicy.grant(block,n)) return false;
        const auto status=hostWrite4k(0,nxPolicy.writeLba,n,src,true);
        nxPolicy.finish(status==kIOReturnSuccess);
        return status==kIOReturnSuccess;
#endif
    }
};
struct OwnerBuffer {
    uint8_t *data;
    uint64_t read(uint64_t at,void *dst,uint64_t bytes) {
        memcpy(dst,data+at,bytes);return bytes;
    }
    uint64_t copy(uint64_t at,const void *src,uint64_t bytes) {
        memcpy(data+at,src,bytes);return bytes;
    }
};
}
extern "C" size_t nx769j_owner_transfer_bytes(uint64_t off,size_t bytes,void *data,int write)
{
#if defined(NX769J_HFS_SHADOW)
    if (write && !nx_shadow_active_locked()) return 0;
#else
    if (write && !nxPolicy.writable) return 0;
#endif
    if (!nxStage || !nx769j_owner_health() || !nxPolicy.probeData ||
        !data || !bytes || off>=nxPolicy.blocks()*nx_owner::Page ||
        bytes>nxPolicy.blocks()*nx_owner::Page-off) return 0;
    if (write) nx_shutdown_note_locked(NX_UFS_WRITE_SEEN,NX_UFS_SYNC_OK);
#if defined(NX769J_HFS_SHADOW)
    if (write) {
        const uint64_t first=off/nx_owner::Page;
        const uint64_t last=(off+bytes-1)/nx_owner::Page;
        const bool ready=nxShadow.reserve(first,uint32_t(last-first+1));
        nx_shadow_publish_locked(ready);
        if (!ready) {
            if (nxShadow.failed) nxPolicy.finish(false);
            nx_shutdown_note_locked(NX_UFS_TRANSFER_ERROR,NX_UFS_SYNC_OK);
            IOLog("NX769J HFSX shadow rejected off=%llu bytes=%llu remaining=%llu frozen=%u failed=%u physical_writes=disabled\n",
                (unsigned long long)off,(unsigned long long)bytes,nxShadow.remaining(),
                unsigned(nxShadow.frozen),unsigned(nxShadow.failed));
            return 0;
        }
    }
#endif
    OwnerTransfer disk;
    OwnerBuffer buffer{static_cast<uint8_t *>(data)};
#ifdef NX769J_HFS_SHADOW_GROW
    // Preserve the ordinary 4 GiB APFS check during pre-mount admission.
    size_t done=nxPolicy.hfs ?
        nx_owner::detail::transferBounded<NX_HFS_MEDIA_BLOCKS>(disk,buffer,write,off,bytes,nxStage) :
        nx_owner::transfer(disk,buffer,write,off,bytes,nxStage);
#elif defined(NX769J_HFS_16G)
    if (!nxPolicy.hfs) return 0;
    size_t done=0;
#ifdef NX769J_HFS_ALIGNED
    // Skip only the nxStage copy. ShengUfs still owns the DMA pages and
    // copies a read to the BSD mapping only after a successful completion.
    static_assert(kDataMax==nx_owner::Chunk*nx_owner::Page, "HFSX command size");
    if (!gZeroCopy && !((off | bytes | reinterpret_cast<uintptr_t>(data)) & (nx_owner::Page-1))) {
        while (done<bytes) {
            const size_t take=bytes-done<kDataMax ? bytes-done : size_t(kDataMax);
            const uint64_t block=(off+done)/nx_owner::Page;
            const uint32_t count=uint32_t(take/nx_owner::Page);
            if (!nx_owner::detail::inRange<NX_HFS_BLOCKS>(block,count)) break;
            uint8_t *p=buffer.data+done;
            if (!(write ? disk.write(block,count,p) : disk.read(block,count,p))) break;
            done+=take;
        }
    } else
#endif
    {
        done=nx_owner::detail::transferBounded<NX_HFS_BLOCKS>(disk,buffer,write,off,bytes,nxStage);
    }
#else
    size_t done=nx_owner::transfer(disk,buffer,write,off,bytes,nxStage);
#endif
    if (done==bytes) {
#ifdef NX769J_HFS_SHADOW_PACK
        if (write) nx_shadow_publish_locked(nx_shadow_active_locked());
#endif
        return done;
    }
#if defined(NX769J_HFS_SHADOW)
    nx_shadow_publish_locked(false);
#endif
    nxPolicy.finish(false);
    nx_shutdown_note_locked(NX_UFS_TRANSFER_ERROR,NX_UFS_SYNC_OK);
    IOLog("NX769J OwnerData stopped offset=%llu bytes=%llu done=%llu write=%d poison=%u\n",
          (unsigned long long)off,(unsigned long long)bytes,(unsigned long long)done,
          write,unsigned(gHost.poisoned));
    return done;
}
// APFS admission and the optional overlay require all-or-error semantics.
extern "C" int nx769j_owner_transfer(uint64_t off,size_t bytes,void *data,int write) {
    return !nxPolicy.hfs && bytes && nx769j_owner_transfer_bytes(off,bytes,data,write)==bytes;
}
// Called under nx_disk_lock. Every OwnerData WRITE(10) must complete with
// FUA. There is no deferred writeback or permission to flush the whole LUN.
extern "C" int nx769j_owner_synchronize(void) {
    if (!nxStage || !nxPolicy.probeData || !nx769j_owner_health()) {
        nx_shutdown_note_locked(NX_UFS_SYNC_ERROR,NX_UFS_SYNC_OK);
        return 0;
    }
#if defined(NX769J_HFS_SHADOW)
    if (!nx_shadow_active_locked()) {
        nx_shutdown_note_locked(NX_UFS_SYNC_ERROR,NX_UFS_SYNC_OK);
        return 0;
    }
    static uint64_t next;
    if (nxShadow.written_blocks >= next) {
        IOLog("NX769J HFSX shadow dirty=%llu written=%llu allocated=%llu physical_writes=disabled remaining=%llu budget_blocks=%u\n",
            nxShadow.dirty_blocks,nxShadow.written_blocks,nxShadow.allocated_bytes,
            nxShadow.remaining(),nxShadow.availableBlocks());
#ifdef NX769J_HFS_SHADOW_PACK
        IOLog("NX769J HFSX packed current=%llu recycled=%llu total=%llu\n",
            nxShadow.packed_pairs,nxShadow.recycled_pages,nxShadow.packed_total);
#endif
        next=nxShadow.written_blocks+16384;
    }
#endif
    bool fatal=false;
    if (!nx_controller_idle_locked(&fatal)) {
#if defined(NX769J_HFS_SHADOW)
        nx_shadow_publish_locked(false);
#endif
        nxPolicy.finish(false);
        nx_shutdown_note_locked(NX_UFS_SYNC_ERROR|(fatal?NX_UFS_HW_ERROR:0),NX_UFS_SYNC_OK);
        return 0;
    }
    nx_shutdown_note_locked(NX_UFS_SYNC_OK);
    return 1;
}
extern "C" int nx769j_owner_prepare(void);
// Compatibility entry points used by the optional NativeRamBlock Data overlay.
// The resident root transport has already authenticated GPT and APFS before
// this path is armed; the overlay may only operate in the explicit rw mode.
extern "C" bool nx_owner_open(uint8_t *stage,const uint8_t *seed) {
    if (!stage || !seed) return false;
    if (!nxPolicy.probeData) (void)nx769j_owner_prepare();
    if (!nxPolicy.probeData || nxPolicy.hfs || !nxPolicy.writable || !nx769j_owner_health()) return false;
    if (hostRead4k(0,nx_owner::First,1,stage)!=kIOReturnSuccess) return false;
    return nx_owner::container(stage,seed);
}
extern "C" bool nx_owner_io(uint64_t rel,uint32_t blocks,void *buffer,bool write) {
    if (!buffer || !nx_owner::range(rel,blocks)) return false;
    return nx769j_owner_transfer(rel*nx_owner::Page,
        size_t(blocks)*nx_owner::Page,buffer,write?1:0);
}
extern "C" int nx769j_ufs_drain(void) {
    // Preserve the existing quiescence predicate, including its short
    // circuit on a poisoned or unready host. No flush occurs here.
    const bool drained=!gHost.poisoned && !nxPolicy.writeCount &&
        !__atomic_load_n(&gOutstanding,__ATOMIC_ACQUIRE) &&
        (!gHost.ready || !read32(gHost.hc,0x58));
    const bool idle=drained && gHost.ready;
    const bool fatal=idle && (read32(gHost.hc,0x20)&kUfsFatalStatus);
    uint32_t state=NX_UFS_DRAIN_DONE;
    if (drained) state|=NX_UFS_DRAIN_OK;
    if (idle) state|=NX_UFS_IDLE;
    if (fatal || !gHost.ready || gHost.poisoned) state|=NX_UFS_HW_ERROR;
    if (nxPolicy.failed || !nxHostOnline) state|=NX_UFS_SESSION_ERROR;
#ifndef NX769J_HFS_SHADOW
    const uint32_t required=NX_UFS_ADMITTED|NX_UFS_HFSX|NX_UFS_PHYSICAL|NX_UFS_WRITE_SEEN|
        NX_UFS_SYNC_OK|NX_UFS_DRAIN_OK|NX_UFS_IDLE;
    const uint32_t blocked=NX_UFS_SHADOW|NX_UFS_TRANSFER_ERROR|NX_UFS_SYNC_ERROR|
        NX_UFS_HW_ERROR|NX_UFS_SESSION_ERROR;
    const uint32_t observed=state|nx769j_ufs_shutdown_state();
    if ((observed&required)==required && !(observed&blocked) &&
        nxStage && nxPolicy.hfs && nxPolicy.probeData && nxPolicy.writable)
        state|=NX_UFS_PERSIST_ELIGIBLE;
#endif
#if defined(NX769J_HFS_SHADOW)
    nx_shadow_publish_locked(false);
#endif
    nxHostOnline=false;
    nxPolicy.writable=false;
    nx_shutdown_note_locked(state);
    state=nx769j_ufs_shutdown_state();
    IOLog("NX769J UFS STOP state=0x%x drain=%u idle=%u transfer_error=%u sync_ok=%u sync_error=%u hw_error=%u persist_eligible=%u\n",
        state,unsigned(drained),unsigned(!!(state&NX_UFS_IDLE)),unsigned(!!(state&NX_UFS_TRANSFER_ERROR)),
        unsigned(!!(state&NX_UFS_SYNC_OK)),unsigned(!!(state&NX_UFS_SYNC_ERROR)),
        unsigned(!!(state&NX_UFS_HW_ERROR)),unsigned(!!(state&NX_UFS_PERSIST_ELIGIBLE)));
    return drained;
}
extern "C" int nx769j_owner_validate_apfs(void);
extern "C" int nx769j_resident_verify_manifest(const uint8_t *);
// Called before publishing any BSD node. Re-read both GPT CRCs and authenticate
// the manifest again before allowing Data access on this controller.
extern "C" int nx769j_owner_prepare(void) {
    unsigned mode=0,hfs=0,high=0,low=0;
    PE_parse_boot_argn("nx-hfs",&hfs,sizeof(hfs));
    if (hfs && (hfs!=1 || !PE_parse_boot_argn("nx-hfs-hi",&high,sizeof(high)) ||
        !PE_parse_boot_argn("nx-hfs-lo",&low,sizeof(low)) || !(high|low))) return -1;
    if (!PE_parse_boot_argn("nx-owner-disk",&mode,sizeof(mode)) || !mode) return 0;
#ifdef NX769J_HFS_16G
    unsigned grown=0;
    if (mode!=1 || hfs!=1 || high!=0x145e1624 || low!=0x85db3cbd ||
        !PE_parse_boot_argn("nx-hfs-16",&grown,sizeof(grown)) || grown!=1) return -1;
#elif defined(NX769J_HFS_SHADOW_GROW)
    unsigned expand=0;
    if (mode!=1 || hfs!=1 || high!=0x145e1624 || low!=0x85db3cbd ||
        !PE_parse_boot_argn("nx-hfs-grow",&expand,sizeof(expand)) || expand!=1) return -1;
#elif defined(NX769J_HFS_SHADOW)
    if (mode!=1 || hfs!=1) return -1;
#endif
    if (mode>2 || (hfs && mode!=1) || nxStage || !nx769j_owner_health()) return -1;
    auto *layout=static_cast<RootLayout *>(IOMallocData(sizeof(RootLayout)));
    if (!layout) return -1;
    const char *why="OwnerData geometry";
    bool valid=findRootLayout(layout,&why) && !layout->manifestStatus &&
        layout->gptHeaderCrc==nxHeaderCrc && layout->gptEntriesCrc==nxEntriesCrc &&
        layout->imageBytes==nxPolicy.rootBlocks*NX_BLOCK_BYTES &&
        nx_owner::geometry(layout->userdataFirst,layout->userdataLast,layout->imageBytes);
    IOFreeData(layout,sizeof(RootLayout));
    if (!valid || !nx769j_resident_ufs_read(0,1,gScratch) ||
        !nx769j_resident_verify_manifest(gScratch)) return -1;
    nxStage=gScratch; // No further GPT parsing. The disk lock owns this buffer.
    nxPolicy.probeData=true;
#ifndef NX769J_HFS_16G
    if (hostRead4k(0,nx_owner::First,1,nxStage)!=kIOReturnSuccess ||
        !nx_owner::validHeader(nxStage) || !nx769j_owner_validate_apfs() ||
        (mode==2 && !hostStoreOpen(nx_owner::First,nx_owner::Blocks))) {
        nxPolicy.probeData=false;
        return -1;
    }
#endif
    if (hfs) {
        // The original layout closes its APFS read grant here. A grown
        // volume never opens that overlapping APFS window.
        nxPolicy.hfs=true;
        nx_hfs::Journal journal{};
        auto read=[](uint64_t block,uint8_t *dst) {
            return !nxPolicy.writable && nxPolicy.range(block,1) &&
                hostRead4k(0,NX_HFS_FIRST+block,1,dst)==kIOReturnSuccess;
        };
        const char *failure=nx_hfs::checkJournal(read,nxStage,kDataMax,high,low,journal);
#if defined(NX769J_HFS_SHADOW)
        if (failure || !nxShadow.init() || !nxShadow.prime(journal)) {
            if (!failure) nxShadow.destroy();
#else
        if (failure || !hostStoreOpen(NX_HFS_FIRST,NX_HFS_BLOCKS)) {
#endif
            nxPolicy.probeData=false;
            nxPolicy.finish(false);
            IOLog("NX769J HFSX admission refused, no write grant stage=%s\n",failure?failure:"window");
            return -1;
        }
        IOLog("NX769J HFSX JIB=%u journal=%u blocks=%u sector=%u dirty=%u\n",
              journal.info,journal.first,journal.blocks,journal.sector,unsigned(journal.dirty));
#ifdef NX769J_HFS_16G
#ifdef NX769J_HFS_ALIGNED
        IOLog("NX769J HFSX 16GiB admitted first=%llu end=%llu aligned=1\n",
#else
        IOLog("NX769J HFSX 16GiB admitted first=%llu end=%llu\n",
#endif
              NX_HFS_FIRST,NX_HFS_FIRST+NX_HFS_BLOCKS);
#endif
#if defined(NX769J_HFS_SHADOW)
        nx_shadow_publish_locked(true);
        IOLog("NX769J HFSX shadow base=read-only volatile=1 limit=%llu remaining=%llu budget_blocks=%u\n",
            nx_shadow::Disk::Limit,nxShadow.remaining(),nxShadow.availableBlocks());
#else
        nxPolicy.writable=true;
        IOLog("NX769J HFSX LUN0 first=%llu blocks=%llu FUA=1\n",NX_HFS_FIRST,NX_HFS_BLOCKS);
#endif
        nx_shutdown_admit_locked();
        return 3;
    }
    nxPolicy.writable=mode==2;
    nx_shutdown_admit_locked();
    return int(mode);
}
