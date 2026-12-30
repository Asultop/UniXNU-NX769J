// SPDX-License-Identifier: BSD-2-Clause-Patent
// Mock the UFS host and BSD buffer API around both resident implementations.
#include <cassert>
#include <atomic>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>
#include <memory>
#include <mutex>
#include <thread>
#include <sys/types.h>
#ifdef NX769J_HFS_16G
#include <array>
#include <map>
#include <string>
#endif
#include "../storage/Nx769jResidentUfs.h"

static constexpr unsigned kDataMax=NX_READ_BLOCKS*NX_BLOCK_BYTES, kUfsFatalStatus=0x71880;
static uint8_t scratch[kDataMax], payload[kDataMax*2];
static auto *gScratch=scratch;
static nx_ufs::Policy nxPolicy;
static struct { bool ready,poisoned; unsigned hc; } gHost;
static unsigned gOutstanding,doorbell,interrupts,reads,writes,failRead,failWrite;
static unsigned registerReads,syncCalls;
static bool gZeroCopy;
static struct nx_resident_page nx769j_resident_page;
static std::mutex nx_disk_lock;
static std::atomic<unsigned> lockAttempts;
static thread_local bool locked;
static void lck_mtx_lock(std::mutex *lock) {
    assert(!locked && lock==&nx_disk_lock);
    ++lockAttempts;
    lock->lock();
    locked=true;
}
static void lck_mtx_unlock(std::mutex *lock) {
    assert(locked && lock==&nx_disk_lock);
    locked=false;
    lock->unlock();
}
static unsigned read32(unsigned,unsigned reg) {
    assert(locked && (reg==0x58 || reg==0x20));
    ++registerReads;
    return reg==0x58?doorbell:interrupts;
}
using IOReturn=int;
static constexpr int kIOReturnSuccess=0;
#ifdef NX769J_HFS_16G
static std::map<uint64_t,std::array<uint8_t,4096>> pages;
static std::map<std::string,unsigned> args{
    {"nx-owner-disk",1}, {"nx-hfs",1}, {"nx-hfs-16",1},
    {"nx-hfs-hi",0x145e1624}, {"nx-hfs-lo",0x85db3cbd}
};
static bool storeOpen, badGpt, badRoot;
static bool permits(uint64_t lba,unsigned n,bool write) {
    uint8_t u[32]={};
    u[0]=1;u[1]=write?0x20:0x40;u[3]=7;
    u[13]=uint8_t(n>>4);u[14]=uint8_t(n<<4);
    u[16]=write?0x2a:0x28;u[17]=write?8:0;
    for (unsigned i=0;i<4;++i) u[18+i]=uint8_t(lba>>(24-i*8));
    u[24]=uint8_t(n);
    return nxPolicy.allows(u,write?1:2,n*4096,7);
}
static int hostRead4k(unsigned lun,uint64_t first,unsigned n,void *dst) {
    assert(locked && !lun && permits(first,n,false));
    if (++reads==failRead) return EIO;
    if (first==NX_UNIXNU_FIRST) return 0;
    assert(first>=NX_HFS_FIRST && first+n<=124002048 && n && n<=32);
    for (unsigned i=0;i<n;++i)
        memcpy(static_cast<uint8_t *>(dst)+4096*i,pages[first-NX_HFS_FIRST+i].data(),4096);
    return 0;
}
#ifndef NX769J_HFS_SHADOW
static int hostWrite4k(unsigned lun,uint64_t first,unsigned n,void *src,bool fua) {
    assert(locked && !lun && storeOpen && fua && permits(first,n,true));
    assert(!permits(first-1,n,true) && !permits(first+1,n,true));
    assert(first>=NX_HFS_FIRST && first+n<=124002048 && n && n<=32);
    if (++writes==failWrite) return EIO;
    for (unsigned i=0;i<n;++i)
        memcpy(pages[first-NX_HFS_FIRST+i].data(),static_cast<uint8_t *>(src)+4096*i,4096);
    return 0;
}
#endif
#else
static uint8_t media[kDataMax*2];
static int hostRead4k(unsigned lun,uint64_t first,unsigned n,void *dst) {
    const uint64_t base=nxPolicy.hfs ? NX_HFS_FIRST : nx_owner::First;
    assert(locked && !lun && first>=base && nxPolicy.range(first-base,n));
#ifdef NX769J_HFS_SHADOW_GROW
    if (first==NX_HFS_FIRST+NX_HFS_ORIGINAL_BLOCKS-1) {
        assert(n==1);
        if (++reads==failRead) return EIO;
        memset(dst,0x6e,4096);
        return 0;
    }
#endif
    assert(first-base+n<=2*NX_READ_BLOCKS);
    if (++reads==failRead) return EIO;
    memcpy(dst,media+(first-base)*NX_BLOCK_BYTES,n*NX_BLOCK_BYTES);
    return 0;
}
#ifndef NX769J_HFS_SHADOW
static int hostWrite4k(unsigned lun,uint64_t first,unsigned n,void *src,bool fua) {
    assert(locked && !lun && fua && nxPolicy.writeCount==n && nxPolicy.writeLba==first);
    const uint64_t base=nxPolicy.hfs ? NX_HFS_FIRST : nx_owner::First;
    assert(first>=base && first-base+n<=2*NX_READ_BLOCKS);
    if (++writes==failWrite) return EIO;
    memcpy(media+(first-base)*NX_BLOCK_BYTES,src,n*NX_BLOCK_BYTES);
    return 0;
}
#endif
#endif
static struct {const char *stage;} gRootDiagnostic;
struct RootLayout {
    uint64_t manifestStatus,userdataFirst,userdataLast,windows,objects,imageBytes;
    uint32_t gptHeaderCrc,gptEntriesCrc;
};
static unsigned stopReports;
static void IOLog(const char *format,...) {
    if (!strncmp(format,"NX769J UFS STOP ",16)) ++stopReports;
}
static bool hostBringUp(const char **) {return false;}
#ifdef NX769J_HFS_16G
static bool PE_parse_boot_argn(const char *name,unsigned *value,size_t size) {
    assert(size==sizeof(*value));
    auto it=args.find(name);
    if (it==args.end()) return false;
    *value=it->second;
    return true;
}
static bool findRootLayout(RootLayout *layout,const char **) {
    *layout={0,NX_UNIXNU_FIRST,124002047,2,2,nxPolicy.rootBlocks*4096,unsigned(badGpt),0};
    return true;
}
#ifndef NX769J_HFS_SHADOW
static bool hostStoreOpen(uint64_t first,uint64_t blocks) {
    assert(first==119807744 && blocks==4194304 && !storeOpen && reads==7);
    return storeOpen=true;
}
#endif
extern "C" int nx769j_owner_validate_apfs() {abort();}
extern "C" int nx769j_resident_verify_manifest(const uint8_t *) {return !badRoot;}
#else
static bool PE_parse_boot_argn(const char *,unsigned *,size_t) {return false;}
static bool findRootLayout(RootLayout *,const char **) {return false;}
static bool hostStoreOpen(uint64_t,uint64_t) {return false;}
extern "C" int nx769j_owner_validate_apfs() {return 0;}
extern "C" int nx769j_resident_verify_manifest(const uint8_t *) {return 0;}
#endif
static void *IOMallocData(size_t n) {return malloc(n);}
static void IOFreeData(void *p,size_t) {free(p);}
#include "../storage/Nx769jResidentDirect.inc"

#ifdef _WIN32
// XNU passes a byte pointer and an unsigned ioctl command to d_ioctl.
using caddr_t=char *;
using u_long=unsigned long;
#endif
struct proc;
struct MockBuf {
    dev_t dev;
    int64_t block;
    uint32_t length,flags,resid;
    int error,done;
};
using buf_t=MockBuf *;
static int mapError,unmapError;
static int buf_map(buf_t,caddr_t *p) {*p=(char *)payload;return mapError;}
static int buf_unmap(buf_t) {return unmapError;}
static void buf_biodone(buf_t bp) {assert(!locked);++bp->done;}
static void buf_seterror(buf_t bp,int e) {bp->error=e;}
static void buf_setresid(buf_t bp,uint32_t n) {bp->resid=n;}
#define buf_device(bp) ((bp)->dev)
#define buf_count(bp) ((bp)->length)
#define buf_flags(bp) ((bp)->flags)
#define buf_blkno(bp) ((bp)->block)
#define minor(d) ((unsigned)(d))
#define makedev(m,i) ((dev_t)(i))
#define NODEV ((dev_t)-1)
enum { FWRITE=2,B_READ=1,B_FUA=0x400,D_DISK=1,DEVFS_BLOCK,UID_ROOT,GID_WHEEL,eno_dump };
enum { DKIOCGETFEATURES,DKIOCGETMAXBYTECOUNTREAD,DKIOCGETMAXBYTECOUNTWRITE,
    DKIOCGETMAXSEGMENTBYTECOUNTREAD,DKIOCGETMAXSEGMENTBYTECOUNTWRITE,
    DKIOCGETMAXSEGMENTCOUNTREAD,DKIOCGETMAXSEGMENTCOUNTWRITE,DKIOCGETCOMMANDPOOLSIZE,
    DKIOCGETMINSEGMENTALIGNMENTBYTECOUNT,DKIOCISSOLIDSTATE,DKIOCISVIRTUAL,
    DKIOCGETBLOCKSIZE,DKIOCSETBLOCKSIZE,DKIOCGETPHYSICALBLOCKSIZE,DKIOCGETBLOCKCOUNT,
    DKIOCGETMAXBLOCKCOUNTREAD,DKIOCGETMAXBLOCKCOUNTWRITE,DKIOCISWRITABLE,
    DKIOCSYNCHRONIZE,DKIOCSYNCHRONIZECACHE,DKIOCUNMAP,DKIOCFORMAT };
enum { DK_FEATURE_FORCE_UNIT_ACCESS=1,DK_FEATURE_BARRIER=2,DK_SYNCHRONIZE_OPTION_BARRIER=2 };
struct dk_synchronize_t {uint64_t offset,length;uint32_t options;uint8_t reserved0160[4];};
struct bdevsw {
    int (*d_open)(dev_t,int,int,proc *),(*d_close)(dev_t,int,int,proc *);
    void (*d_strategy)(buf_t);
    int (*d_ioctl)(dev_t,u_long,caddr_t,int,proc *);
    int d_dump,(*d_psize)(dev_t),d_type;
};
static int bdevsw_add(int,const bdevsw *) {return 1;}
static void bdevsw_remove(int,const bdevsw *) {}
static void *devfs_make_node(dev_t,int,int,int,int,const char *) {return payload;}
static void devfs_remove(void *) {}
extern "C" int nx769j_verified_read(unsigned,uint64_t,size_t,uint8_t *) {return 0;}
extern "C" int counted_synchronize(void) {
    assert(locked);
    ++syncCalls;
    return nx769j_owner_synchronize();
}
#define nx769j_owner_synchronize counted_synchronize
extern "C" {
#include "../drivers/Nx769jResidentDisk.inc"
}
#undef nx769j_owner_synchronize

static void reset(bool writable=true) {
    assert(!locked);
    nxPolicy={};
    __atomic_store_n(&nxShutdownState,0,__ATOMIC_RELEASE);
    nxPolicy.rootBlocks=3997952;
    nxPolicy.probeData=nxHostOnline=true;
    disk_stopped=0;
    nx769j_resident_page.stop=0;
    nx769j_resident_page.online=2;
    nx769j_resident_page.blocks=NX_UNIXNU_BLOCKS;
    nxPolicy.writable=writable;
    nxStage=gScratch;
    gHost={true,false,1};
    disk_major=1;
    owner_mode=writable?2:1;
    disk_bytes[2]=nx_owner::Blocks*nx_owner::Page;
    logical[2]=4096;
    gOutstanding=doorbell=interrupts=reads=writes=failRead=failWrite=0;
    mapError=unmapError=0;
}
static int ctl(unsigned op,void *p=nullptr,unsigned index=2) {
    int e=disk_ioctl(index,op,(char *)p,0,nullptr);
    assert(!locked);
    return e;
}
static void io(int64_t block,uint32_t n,unsigned flags,int err,unsigned resid) {
    MockBuf b{2,block,n,flags,0,0,0};
    disk_strategy(&b);
    assert(b.done==1 && b.error==err && b.resid==resid && !locked);
}
static void shutdown_cases() {
#ifdef NX769J_HFS_SHADOW
    constexpr bool physical=false;
#else
    constexpr bool physical=true;
#ifdef NX769J_HFS_16G
    storeOpen=true;
#endif
#endif
    const uint32_t mode=NX_UFS_ADMITTED|NX_UFS_HFSX|(physical?NX_UFS_PHYSICAL:NX_UFS_SHADOW);
    auto admit=[&] {
        reset(physical);
#ifdef NX769J_HFS_SHADOW
        // Each case represents a new boot. A failed shadow stays failed.
        if (nxShadow.allocated_bytes) nxShadow.destroy();
        std::destroy_at(&nxShadow);
        std::construct_at(&nxShadow);
        assert(nxShadow.init());
#endif
        nxPolicy.hfs=true;
        owner_mode=3;
        disk_bytes[2]=NX_HFS_MEDIA_BLOCKS*4096;
        lck_mtx_lock(&nx_disk_lock);
        nx_shutdown_admit_locked();
        assert(nx769j_ufs_shutdown_state()==mode);
        lck_mtx_unlock(&nx_disk_lock);
    };
    enum { CLEAN, NO_WRITES, NO_SYNC, AFTER_SYNC, FATAL, OUTSTANDING, BELL, POISONED,
           OFFLINE, BAD_SYNC, BAD_TRANSFER, FINAL_FATAL, FINAL_OUTSTANDING, FINAL_BELL,
           COUNT };
    for (int fault=CLEAN;fault<COUNT;++fault) {
        admit();
        if (fault!=NO_WRITES) {
            io(0,4096,B_FUA,0,0);
            assert(nx769j_ufs_shutdown_state()==(mode|NX_UFS_WRITE_SEEN));
        }
        const bool finalError=fault==FINAL_FATAL || fault==FINAL_OUTSTANDING || fault==FINAL_BELL;
        const bool finalOK=fault==NO_SYNC || fault==AFTER_SYNC;
        if (fault!=NO_SYNC && fault!=NO_WRITES && !finalError) {
            assert(!ctl(DKIOCSYNCHRONIZECACHE));
            assert(nx769j_ufs_shutdown_state()&NX_UFS_SYNC_OK);
        }
        switch (fault) {
        case AFTER_SYNC:
            io(1,4096,B_FUA,0,0);
            assert(!(nx769j_ufs_shutdown_state()&NX_UFS_SYNC_OK));
            break;
        case FATAL: case FINAL_FATAL: interrupts=kUfsFatalStatus;break;
        case OUTSTANDING: case FINAL_OUTSTANDING: gOutstanding=1;break;
        case BELL: case FINAL_BELL: doorbell=1;break;
        case POISONED: gHost.poisoned=true;break;
        case OFFLINE: gHost.ready=false;break;
        case BAD_SYNC:
            interrupts=kUfsFatalStatus;
            assert(ctl(DKIOCSYNCHRONIZECACHE)==EIO);
            interrupts=0; // Preserve the fault even when the IRQ clears.
            break;
        case BAD_TRANSFER:
            if (physical) {
                failWrite=writes+1;
                io(3,4096,B_FUA,EIO,4096);
            } else {
                failRead=reads+1;
                io(12,4096,B_READ,EIO,4096);
            }
            assert(ctl(DKIOCSYNCHRONIZECACHE)==EIO);
            break;
        }
        assert(!(nx769j_ufs_shutdown_state()&(NX_UFS_DRAIN_DONE|NX_UFS_PERSIST_ELIGIBLE)));
        const bool drained=!doorbell && !gOutstanding && !gHost.poisoned;
        const unsigned logged=stopReports, dataWrites=writes, dataReads=reads, syncs=syncCalls;
        assert(nx769j_resident_disk_stop()==drained && stopReports==logged+1);
        assert(syncCalls==syncs+unsigned(finalOK || finalError));
        assert(reads==dataReads && writes==dataWrites && (physical || !writes));
        const unsigned attempts=lockAttempts;
        uint32_t state=nx769j_ufs_shutdown_state();
        assert(lockAttempts==attempts && (state&mode)==mode && (state&NX_UFS_DRAIN_DONE));
        assert(!!(state&NX_UFS_DRAIN_OK)==drained);
        assert(!!(state&NX_UFS_IDLE)==(drained && fault!=OFFLINE));
        assert(!!(state&NX_UFS_TRANSFER_ERROR)==(fault==BAD_TRANSFER));
        const bool syncError=fault==BAD_TRANSFER || fault==BAD_SYNC || finalError;
        assert(!!(state&NX_UFS_SYNC_ERROR)==syncError);
        assert(!!(state&NX_UFS_SYNC_OK)==(!syncError && fault!=NO_WRITES));
        assert(!!(state&NX_UFS_HW_ERROR)==(fault==FATAL || fault==FINAL_FATAL ||
            fault==POISONED || fault==OFFLINE || fault==BAD_SYNC));
        assert(!!(state&NX_UFS_SESSION_ERROR)==syncError);
        assert(!!(state&NX_UFS_PERSIST_ELIGIBLE)==(physical && (fault==CLEAN || finalOK)));
        if (fault==CLEAN || finalOK) assert(state==(physical?0x1e5bu:0xe57u));

        // A second stop sees the original drain even if the controller has changed.
        const unsigned mmio=registerReads;
        gOutstanding=drained?1:0;
        doorbell=interrupts=0;
        gHost.poisoned=false;
        assert(nx769j_resident_disk_stop()==drained && stopReports==logged+1);
        assert(ctl(DKIOCSYNCHRONIZECACHE)==EIO && nx769j_ufs_shutdown_state()==state);
        assert(registerReads==mmio && syncCalls==syncs+unsigned(finalOK || finalError));
        assert(reads==dataReads && writes==dataWrites);
    }

    // Fault latches independently forbid another fence. Exercise stale or
    // incomplete admission, a closing service, and live transport failures.
    enum { TRANSFER_LATCH, SYNC_LATCH, HOST_LATCH, SESSION_LATCH, NOT_ADMITTED,
           NOT_HFS, NEITHER, BOTH, WRONG_OWNER, STOPPED, SERVICE_DOWN, HOST_DOWN,
           HOST_POISON, GRANT, NO_STAGE, NO_PROBE, SESSION_DOWN, FAILED, SKIPS };
    for (int skip=TRANSFER_LATCH;skip<SKIPS;++skip) {
        admit();
        io(0,4096,B_FUA,0,0);
        uint32_t state=nx769j_ufs_shutdown_state();
        switch (skip) {
        case TRANSFER_LATCH: state|=NX_UFS_TRANSFER_ERROR;break;
        case SYNC_LATCH: state|=NX_UFS_SYNC_ERROR;break;
        case HOST_LATCH: state|=NX_UFS_HW_ERROR;break;
        case SESSION_LATCH: state|=NX_UFS_SESSION_ERROR;break;
        case NOT_ADMITTED: state&=~NX_UFS_ADMITTED;break;
        case NOT_HFS: state&=~NX_UFS_HFSX;break;
        case NEITHER: state&=~(NX_UFS_PHYSICAL|NX_UFS_SHADOW);break;
        case BOTH: state|=NX_UFS_PHYSICAL|NX_UFS_SHADOW;break;
        case WRONG_OWNER: owner_mode=2;break;
        case STOPPED: nx769j_resident_page.stop=1;break;
        case SERVICE_DOWN: nx769j_resident_page.online=1;break;
        case HOST_DOWN: gHost.ready=false;break;
        case HOST_POISON: gHost.poisoned=true;break;
        case GRANT: nxPolicy.writeCount=1;break;
        case NO_STAGE: nxStage=nullptr;break;
        case NO_PROBE: nxPolicy.probeData=false;break;
        case SESSION_DOWN: nxHostOnline=false;break;
        case FAILED: nxPolicy.failed=true;break;
        }
        __atomic_store_n(&nxShutdownState,state,__ATOMIC_RELEASE);
        const unsigned syncs=syncCalls, dataReads=reads, dataWrites=writes;
        assert(nx769j_resident_disk_stop()==(skip!=GRANT && skip!=HOST_POISON));
        const uint32_t result=nx769j_ufs_shutdown_state();
        assert((result&state)==state && (result&NX_UFS_DRAIN_DONE));
        assert(!(result&(NX_UFS_SYNC_OK|NX_UFS_PERSIST_ELIGIBLE)));
        assert(syncCalls==syncs && reads==dataReads && writes==dataWrites);
    }

    // Queue stop while the last writer holds the mutex. The final fence
    // must observe this write even though an earlier sync already succeeded.
    admit();
    assert(!ctl(DKIOCSYNCHRONIZECACHE));
    lck_mtx_lock(&nx_disk_lock);
    const unsigned attempts=lockAttempts, syncs=syncCalls;
    int result=0;
    std::thread stop([&] { result=nx769j_resident_disk_stop(); });
    while (lockAttempts==attempts) std::this_thread::yield();
    assert(nx769j_owner_transfer_bytes(4096,4096,payload,1)==4096);
    const unsigned dataReads=reads, dataWrites=writes;
    lck_mtx_unlock(&nx_disk_lock);
    stop.join();
    assert(result==1 && syncCalls==syncs+1);
    assert(nx769j_ufs_shutdown_state()==(physical?0x1e5bu:0xe57u));
    io(0,4096,B_FUA,EIO,4096);
    assert(reads==dataReads && writes==dataWrites);
#ifdef NX769J_HFS_SHADOW
    nxShadow.destroy();
#endif
    printf("PASS %u shutdown cases, %u skipped fences and a queued stop\n",unsigned(COUNT),unsigned(SKIPS));
}
#ifdef NX769J_HFS_SHADOW
static void shadow_capacity_fault(uint64_t first) {
    assert(logical[2]==512 && nx769j_hfs_shadow_active());
    memset(payload,0x29,4096);
    io(first*8,4096,B_FUA,0,0);
    assert(nx769j_hfs_shadow_budget()>0 && !writes);
    // Eight new slabs cover the first 128 KiB. The next chunk cannot fit,
    // even with spare slots in the current slab. Reject both together.
    nxShadow.allocated_bytes=nx_shadow::Disk::Limit-8*16384;
    const auto charged=nxShadow.allocated_bytes;
    const auto written=nxShadow.written_blocks;
    const auto dirty=nxShadow.dirty_blocks;
    const auto before=reads;
    const unsigned bytes=kDataMax+4*4096;
    memset(payload,0xce,bytes);
    io(first*8+1,bytes,B_FUA,EIO,bytes);
    assert(nxShadow.frozen && !nxShadow.failed && !nxPolicy.failed);
    assert(!nx769j_hfs_shadow_active() && nx769j_hfs_shadow_budget()<0);
    assert(nxShadow.allocated_bytes==charged && nxShadow.written_blocks==written);
    assert(nxShadow.dirty_blocks==dirty && !writes && reads==before);
    io(first*8,4096,B_FUA,EIO,4096);
    assert(ctl(DKIOCSYNCHRONIZECACHE)==EIO && !nxPolicy.failed);
    io(first*8,4096,B_READ,0,0);
    for (unsigned i=0;i<4096;++i) assert(payload[i]==0x29);
    assert(reads==before && !writes);
    io((first+32)*8,4096,B_READ,0,0);
    assert(reads==before+1 && !writes && !nxPolicy.failed);
    puts("PASS atomic shadow budget refusal, retained reads and failed fences");
}
#endif
#if defined(NX769J_HFS_SHADOW) && !defined(NX769J_HFS_16G)
static void shadow_reset() {
    reset(false);
    nxPolicy.hfs=true;
    owner_mode=3;
    disk_bytes[2]=NX_HFS_MEDIA_BLOCKS*4096;
}
static void shadow_lifecycle() {
    shadow_reset();
    assert(!nx769j_hfs_shadow_active());
    assert(nxShadow.init() && nx769j_hfs_shadow_active());
    owner_mode=1;
    assert(!nx769j_hfs_shadow_active());
    owner_mode=3;
    nx769j_resident_page.online=1;
    assert(!nx769j_hfs_shadow_active());
    nx769j_resident_page.online=2;
    nx769j_resident_page.stop=1;
    assert(!nx769j_hfs_shadow_active() && ctl(DKIOCSYNCHRONIZECACHE)==EIO);
    io(0,4096,B_FUA,EIO,4096);
    shadow_reset();
    nxStage=nullptr;
    assert(!nx769j_hfs_shadow_active());
    nxStage=gScratch;
    for (bool *field:{&nxHostOnline,&gHost.ready,&gHost.poisoned,&nxPolicy.hfs,
                      &nxPolicy.probeData,&nxPolicy.writable,&nxPolicy.failed,&nxShadow.failed}) {
        *field=!*field;
        assert(!nx769j_hfs_shadow_active());
        *field=!*field;
    }
    nxPolicy.writeCount=1;
    assert(!nx769j_hfs_shadow_active());
    nxPolicy.writeCount=0;
    for (auto *flag:{&gOutstanding,&doorbell,&interrupts}) {
        *flag=kUfsFatalStatus;
        assert(!nx769j_hfs_shadow_active());
        *flag=0;
    }
    assert(nx769j_hfs_shadow_active());

    // Queue a mount check while the controller is draining. It must see
    // the final offline state even before the BSD stop flag is published.
    lck_mtx_lock(&nx_disk_lock);
    const unsigned before=lockAttempts;
    bool active=true;
    std::thread probe([&] {active=nx769j_hfs_shadow_active();});
    while (lockAttempts==before) std::this_thread::yield();
    assert(nx769j_ufs_drain());
    lck_mtx_unlock(&nx_disk_lock);
    probe.join();
    assert(!active && !disk_stopped && !nx769j_hfs_shadow_active());
    for (unsigned pending:{0u,1u}) {
        shadow_reset();
        gOutstanding=pending;
        assert(nx769j_resident_disk_stop()==!pending);
        gOutstanding=0;
        assert(disk_stopped && !nxHostOnline && !nx769j_hfs_shadow_active());
        assert(ctl(DKIOCSYNCHRONIZECACHE)==EIO);
        io(0,4096,B_FUA,EIO,4096);
        io(0,4096,B_READ,EIO,4096);
        assert(!reads && !writes && !nxShadow.written_blocks && !nxShadow.read_blocks);
    }
    puts("PASS shadow admission, controller health, serialized query, drain and stop");
}
#endif
// XNU reads 32-bit flags and 64-bit limits. Check the result and the bytes
// immediately following each field, including in the read-only root windows.
template<class T> static void query(unsigned dev,unsigned op,T expected) {
    struct { T value,guard; } reply{T(~expected),T(0x5aa55321)};
    assert(!ctl(op,&reply.value,dev));
    assert(reply.value==expected && reply.guard==T(0x5aa55321));
}
static void root_capabilities() {
    reset(false);
    static_assert(NX_READ_BLOCKS==32 && NX_BLOCK_BYTES==4096 && kDataMax==131072);
    // Signed 24A446 OS and SystemOS sizes. Data remains independent.
    disk_bytes[0]=10223616000ULL;
    disk_bytes[1]=6023020544ULL;
    const unsigned before=lockAttempts;
    for (int mode:{0,1,2,3}) {
        owner_mode=mode;
        for (unsigned i:{0u,1u}) {
            assert(!disk_open(i,0,0,nullptr));
            assert(disk_open(i,FWRITE,0,nullptr)==EROFS);
            assert(disk_size(i)==int(disk_bytes[i]/512));
            for (uint32_t sector:{512u,1024u,2048u,4096u}) {
                assert(!ctl(DKIOCSETBLOCKSIZE,&sector,i));
                query<uint32_t>(i,DKIOCGETBLOCKSIZE,sector);
                query<uint32_t>(i,DKIOCGETPHYSICALBLOCKSIZE,4096);
                query<uint64_t>(i,DKIOCGETBLOCKCOUNT,disk_bytes[i]/sector);
                query<uint32_t>(i,DKIOCISSOLIDSTATE,1);
                query<uint32_t>(i,DKIOCISWRITABLE,0);
                query<uint32_t>(i,DKIOCGETFEATURES,0);
                query<uint64_t>(i,DKIOCGETMAXBLOCKCOUNTREAD,kDataMax/sector);
                query<uint64_t>(i,DKIOCGETMAXBLOCKCOUNTWRITE,0);
                query<uint64_t>(i,DKIOCGETMAXBYTECOUNTREAD,kDataMax);
                query<uint64_t>(i,DKIOCGETMAXBYTECOUNTWRITE,0);
                query<uint64_t>(i,DKIOCGETMAXSEGMENTCOUNTREAD,0);
                query<uint64_t>(i,DKIOCGETMAXSEGMENTCOUNTWRITE,0);
                query<uint64_t>(i,DKIOCGETMAXSEGMENTBYTECOUNTREAD,kDataMax);
                query<uint64_t>(i,DKIOCGETMAXSEGMENTBYTECOUNTWRITE,0);
                query<uint64_t>(i,DKIOCGETMINSEGMENTALIGNMENTBYTECOUNT,1);
                query<uint32_t>(i,DKIOCGETCOMMANDPOOLSIZE,1);
                query<uint32_t>(1-i,DKIOCGETBLOCKSIZE,4096);
            }
            for (uint32_t invalid:{0u,256u,513u,3072u,8192u}) {
                assert(ctl(DKIOCSETBLOCKSIZE,&invalid,i)==EINVAL);
                query<uint32_t>(i,DKIOCGETBLOCKSIZE,4096);
            }
            uint32_t untouched=0xcafe;
            assert(ctl(DKIOCISVIRTUAL,&untouched,i)==ENOTTY && untouched==0xcafe);
            assert(ctl(DKIOCSYNCHRONIZE,nullptr,i)==ENOTTY);
            assert(ctl(DKIOCSYNCHRONIZECACHE,nullptr,i)==ENOTTY);
            assert(ctl(DKIOCUNMAP,nullptr,i)==EROFS && ctl(DKIOCFORMAT,nullptr,i)==EROFS);
            for (unsigned flags:{0u,unsigned(B_FUA)}) {
                MockBuf b{dev_t(i),0,4096,flags,0,0,0};
                disk_strategy(&b);
                assert(b.done==1 && b.error==EROFS && b.resid==b.length);
            }
        }
        uint32_t data=0xfeed;
        if (!mode) {
            assert(ctl(DKIOCISSOLIDSTATE,&data)==ENXIO && data==0xfeed);
        } else {
            query<uint32_t>(2,DKIOCISSOLIDSTATE,1);
            query<uint32_t>(2,DKIOCISVIRTUAL,0);
            query<uint32_t>(2,DKIOCISWRITABLE,mode>=2);
            query<uint32_t>(2,DKIOCGETFEATURES,mode>=2 ? 3 : 0);
            query<uint64_t>(2,DKIOCGETMAXBYTECOUNTWRITE,mode>=2 ? kDataMax : 0);
        }
        assert(ctl(DKIOCGETFEATURES,&data,3)==ENXIO && data==0xfeed);
    }
    assert(!reads && !writes && lockAttempts==before && !locked);
    puts("PASS read-only root SSD status, query widths, geometry and write rejection");
}

#ifdef NX769J_HFS_16G
static void seed() {
    auto put=[](uint8_t *p,uint64_t v,unsigned n=4) {
        for (unsigned i=0;i<n;++i) p[n-1-i]=uint8_t(v>>(8*i));
    };
    for (auto h:{pages[0].data()+1024,pages[NX_HFS_BLOCKS-1].data()+3072}) {
        put(h,0x48580005);put(h+4,0x80002000);put(h+12,25);put(h+16,3881100154);
        put(h+40,4096);put(h+44,NX_HFS_BLOCKS);put(h+104,0x145e162485db3cbdULL,8);
        put(h+112,524288,8);put(h+124,128);put(h+128,1);put(h+132,24);
        put(h+136,4755);put(h+140,104);
    }
    put(pages[0].data()+1024+8,0x4846534a);
    put(pages[NX_HFS_BLOCKS-1].data()+3072+8,0x46534b21);
    auto jib=pages[25].data(),log=pages[26].data();
    put(jib,1);put(jib+36,26*4096,8);put(jib+44,8388608,8);
    put(log,0x4a4e4c78);put(log+4,0x12345678);
    put(log+8,4096,8);put(log+16,8192,8);put(log+24,8388608,8);
    put(log+32,4096);put(log+40,4096);
    uint32_t sum=0;
    for (unsigned i=0;i<44;++i) sum=(sum<<8)^(sum+log[i]);
    put(log+36,~sum);
    pages[1].fill(0xff);
    pages[4858][4095]=1;
    if (const char *path=getenv("NX769J_HFS_16G_METADATA")) {
        FILE *f=fopen(path,"rb");
        assert(f);
        for (uint64_t block:{0ULL,NX_HFS_BLOCKS-1,25ULL,26ULL,1ULL,4858ULL})
            assert(fread(pages[block].data(),1,4096,f)==4096);
        assert(fgetc(f)==EOF && !ferror(f) && !fclose(f));
    }
}
static void grown() {
    static_assert(NX_HFS_BLOCKS==4194304 && nx_owner::Blocks==1048576);
    seed();
    auto publish=[](bool expected,unsigned failedRead=0) {
        reset(false);
        nxStage=nullptr;
        disk_major=-1;
        failRead=failedRead;
        assert(!nxPolicy.grant(0,1) && !nx769j_owner_hfs_blocks());
        const uint64_t sizes[]={10223616000ULL,6023020544ULL};
        assert(nx769j_publish_disks(sizes) && !writes);
        assert(!disk_open(0,0,0,nullptr) && disk_open(1,FWRITE,0,nullptr)==EROFS);
        assert(owner_mode==(expected?3:0) && disk_valid(2)==expected);
        if (!expected)
            assert(!nxPolicy.writable && !storeOpen && !nx769j_owner_hfs_blocks());
    };
    for (auto &kv:args) {
        const unsigned old=kv.second;
        kv.second=old+1;
        publish(false);
        kv.second=old;
    }
    args.erase("nx-hfs-16");
    publish(false);
    args["nx-hfs-16"]=1;
    for (bool *broken:{&badRoot,&badGpt}) {
        *broken=true;publish(false);*broken=false;
    }
    for (unsigned i=1;i<=7;++i) publish(false,i);
    for (auto &b:{&pages[0][1024+44+1],&pages[0][1024+16],&pages[0][1024+104],
                  &pages[NX_HFS_BLOCKS-1][3072+119],&pages[NX_HFS_BLOCKS-1][3072+143],
                  &pages[25][43],&pages[26][36],&pages[1][0],&pages[4858][4095]}) {
        *b^=1;publish(false);*b^=1;
    }
    if (!getenv("NX769J_HFS_16G_METADATA")) {
        const auto primary=pages[0];
        pages[0][1024+6]|=1; // The unmounted flag cannot override a nonempty log.
        memcpy(pages[0].data()+1024+8,"FSK!",4);
        publish(false);
        assert(reads==5 && !storeOpen && !nxPolicy.writable);
        pages[0]=primary;
    }
    publish(true);
    assert((nx769j_ufs_shutdown_state()&(NX_UFS_ADMITTED|NX_UFS_HFSX))==(NX_UFS_ADMITTED|NX_UFS_HFSX));
    assert(reads==7 && disk_size(2)==33554432 && !disk_open(2,FWRITE,0,nullptr));
    query<uint64_t>(2,DKIOCGETBLOCKCOUNT,NX_HFS_BLOCKS);
    assert(!nx769j_owner_transfer(0,4096,payload,0) && !nx_owner_io(0,1,payload,true));
    assert(!permits(NX_HFS_FIRST-1,1,false) && !permits(124002047,2,false));
    assert(!permits(124002048,1,false) && !permits(NX_HFS_FIRST,33,false));
    assert(!nxPolicy.grant(NX_HFS_BLOCKS-1,2) && !nxPolicy.grant(UINT64_MAX,1));
    assert(!permits(1,1,true) && !permits(NX_UNIXNU_FIRST,1,true) && !permits(124002048,1,true));
    uint32_t sector=512;
    assert(!ctl(DKIOCSETBLOCKSIZE,&sector));
    query<uint64_t>(2,DKIOCGETBLOCKCOUNT,33554432);
    for (uint64_t gib:{4,8,12,16}) {
        const uint64_t block=(gib<<21)-1;
        const unsigned bytes=gib==16 ? 512 : kDataMax+512;
        memset(payload,int(gib),bytes);
        io(block,bytes,B_FUA,0,0);
        memset(payload,0,bytes);
        io(block,bytes,B_READ,0,0);
        for (unsigned i=0;i<bytes;++i) assert(payload[i]==gib);
        assert(!ctl(DKIOCSYNCHRONIZECACHE));
    }
    io(33554431,513,B_FUA,EINVAL,513);
    io(33554432,1,B_READ,EINVAL,1);
    io(INT64_MAX,512,B_FUA,EINVAL,512);
#ifdef NX769J_HFS_SHADOW
    assert(nx769j_hfs_shadow_active() && !storeOpen && !writes && !nxPolicy.writable);
    assert(pages[NX_HFS_BLOCKS-1].back()!=16);
    if (getenv("NX769J_TEST_SHADOW_FREEZE")) shadow_capacity_fault(4096);
    failRead=reads+1;
    io(0,4096,B_READ,EIO,4096);
    assert(!nx769j_hfs_shadow_active());
    nxShadow.destroy();
#else
    assert(nx769j_hfs_16g_active() && storeOpen && writes==7 && pages[NX_HFS_BLOCKS-1].back()==16);
    failWrite=writes+2;
    io(8ULL<<21,kDataMax+4096,B_FUA,EIO,4096);
    assert(!nx769j_hfs_16g_active() && !nxPolicy.writeCount);
#endif
    assert(nxPolicy.failed && ctl(DKIOCSYNCHRONIZECACHE)==EIO);
    io(0,4096,B_FUA,EIO,4096);
    puts("PASS 16 GiB HFSX admission, command bounds, strategy and fail-closed errors");
}
#endif

#ifdef NX769J_HFS_SHADOW_GROW
static void growth_boundaries() {
    static_assert(NX_HFS_BLOCKS==786432 && NX_HFS_MEDIA_BLOCKS==4194304);
    assert(nx769j_hfs_shadow_grow_ready() && nx769j_owner_hfs_blocks()==NX_HFS_MEDIA_BLOCKS);
    query<uint64_t>(2,DKIOCGETBLOCKCOUNT,NX_HFS_MEDIA_BLOCKS*8);
    const uint64_t old=NX_HFS_ORIGINAL_BLOCKS*8;
    auto allowed=[](uint64_t sector,unsigned count) {
        uint8_t u[32]={};
        u[0]=1;u[1]=0x40;u[3]=7;
        u[13]=uint8_t(count>>4);u[14]=uint8_t(count<<4);u[16]=0x28;
        for (unsigned i=0;i<4;++i) u[18+i]=uint8_t(sector>>(24-i*8));
        u[24]=uint8_t(count);
        return nxPolicy.allows(u,2,count*4096,7);
    };
    assert(allowed(NX_HFS_FIRST+NX_HFS_ORIGINAL_BLOCKS-1,1));
    assert(!allowed(NX_HFS_FIRST+NX_HFS_ORIGINAL_BLOCKS-1,2));
    assert(!allowed(NX_HFS_FIRST+NX_HFS_ORIGINAL_BLOCKS,1) && !allowed(nx_owner::First,1));
    unsigned before=reads;
    memset(payload,0x55,8192);
    io(old-8,8192,B_READ,0,0);
    for (unsigned i=0;i<8192;++i) assert(payload[i]==(i<4096?0x6e:0));
    memset(payload,0x97,1024);
    io(old-1,1024,B_FUA,0,0);
    io(old-8,8192,B_READ,0,0);
    for (unsigned i=0;i<8192;++i) assert(payload[i]==(i<3584 ? 0x6e : i<4608 ? 0x97 : 0));
    assert(reads==before+2 && !writes);
    for (uint64_t end : {4ULL,8ULL,12ULL,16ULL}) {
        const uint64_t sector=end*(1u<<21);
        memset(payload,0xbc,512);
        io(sector-1,512,B_FUA,0,0);
        memset(payload,0x13,4096);
        io(sector-8,4096,B_READ,0,0);
        for (unsigned i=0;i<4096;++i) assert(payload[i]==(i<3584?0:0xbc));
    }
    assert(reads==before+2 && !writes && !nxPolicy.writable && !nxPolicy.writeCount);
    assert(!ctl(DKIOCSYNCHRONIZECACHE));
    puts("PASS RAM growth, split old header, no upper DMA or writes, 4/8/12/16 GiB");
}
#endif
int main() {
    if (getenv("NX769J_TEST_STOP")) { shutdown_cases();return 0; }
    root_capabilities();
#if defined(NX769J_HFS_16G)
    grown();
#elif defined(NX769J_HFS_SHADOW)
    reset(false);
    lck_mtx_lock(&nx_disk_lock);
    assert(!nx769j_owner_transfer_bytes(0,4096,payload,1));
    lck_mtx_unlock(&nx_disk_lock);
    shadow_lifecycle();
    shadow_reset();
    assert(nx769j_hfs_shadow_active());
    uint32_t sector=512;
    assert(!ctl(DKIOCSETBLOCKSIZE,&sector));
    memset(media,0x93,sizeof(media));
    memset(payload,0x71,sizeof(payload));
    io(7,1024,B_FUA,0,0);
    assert(!writes && reads==1 && nxShadow.base_blocks==2 && nxShadow.dirty_blocks==2);
    assert(!ctl(DKIOCSYNCHRONIZECACHE));
    memset(payload,0,sizeof(payload));
    io(0,12288,B_READ,0,0);
    for (unsigned i=0;i<12288;++i) {
        assert(media[i]==0x93);
        assert(payload[i]==(i>=3584 && i<4608 ? 0x71 : 0x93));
    }
    assert(!writes && reads==2 && nxShadow.base_blocks==3 && !nxPolicy.writable && !nxPolicy.writeCount);
    io(NX_HFS_MEDIA_BLOCKS*8-1,1024,B_FUA,EINVAL,1024);
#ifdef NX769J_HFS_SHADOW_GROW
    growth_boundaries();
#endif
    if (getenv("NX769J_TEST_SHADOW_FREEZE")) shadow_capacity_fault(0);
    failRead=reads+1;
    io(16,4096,B_READ,EIO,4096);
    assert(!nx769j_hfs_shadow_active() && nxPolicy.failed);
    assert(ctl(DKIOCSYNCHRONIZECACHE)==EIO);
    io(0,4096,B_FUA,EIO,4096);
    assert(!writes && reads==failRead);
    nxShadow.destroy();
    puts("PASS isolated HFSX strategy, partial sectors, flush and read failure");
#else
    reset();
    assert(!nx769j_hfs_physical_active());
    nxPolicy.hfs=true;
    assert(!nx769j_hfs_physical_active());
    owner_mode=3;
    assert(nx769j_hfs_physical_active() && !locked);
    nxPolicy.writable=false;
    assert(!nx769j_hfs_physical_active());
    nxPolicy.writable=true;
    gOutstanding=1;
    assert(!nx769j_hfs_physical_active());
    gOutstanding=0;
    doorbell=1;
    assert(!nx769j_hfs_physical_active());
    doorbell=0;
    disk_stopped=1;
    assert(!nx769j_hfs_physical_active() && !locked);
    reset(false);
    uint32_t features=99;
    uint64_t count=99;
    assert(!ctl(DKIOCGETFEATURES,&features) && !features);
    assert(!ctl(DKIOCGETMAXBYTECOUNTWRITE,&count) && !count);
    assert(disk_open(2,FWRITE,0,nullptr)==EROFS);
    io(0,4096,B_FUA,EROFS,4096);
    assert(!reads && !writes && !ctl(DKIOCSYNCHRONIZECACHE));
    assert(ctl(DKIOCSYNCHRONIZECACHE,nullptr,0)==ENOTTY);
    assert(ctl(DKIOCSYNCHRONIZECACHE,nullptr,3)==ENXIO);
    reset();
    assert(!ctl(DKIOCGETFEATURES,&features) && features==3);
    assert(ctl(DKIOCUNMAP)==EROFS && ctl(DKIOCFORMAT)==EROFS);
    for (unsigned op:{DKIOCGETMAXBYTECOUNTREAD,DKIOCGETMAXBYTECOUNTWRITE,
                      DKIOCGETMAXSEGMENTBYTECOUNTREAD,DKIOCGETMAXSEGMENTBYTECOUNTWRITE})
        assert(!ctl(op,&count) && count==kDataMax);
    for (unsigned op:{DKIOCGETMAXSEGMENTCOUNTREAD,DKIOCGETMAXSEGMENTCOUNTWRITE})
        assert(!ctl(op,&count) && !count);
    assert(!ctl(DKIOCGETMINSEGMENTALIGNMENTBYTECOUNT,&count) && count==1);
    assert(!ctl(DKIOCGETCOMMANDPOOLSIZE,&features) && features==1);
    uint32_t size=512;
    assert(!ctl(DKIOCSETBLOCKSIZE,&size));
    assert(!ctl(DKIOCGETBLOCKCOUNT,&count) && count==(4ULL<<30)/512);
    assert(!ctl(DKIOCGETMAXBLOCKCOUNTWRITE,&count) && count==256);
    assert(!ctl(DKIOCGETPHYSICALBLOCKSIZE,&size) && size==4096);
    dk_synchronize_t req{};
    assert(ctl(DKIOCSYNCHRONIZE)==EINVAL && !ctl(DKIOCSYNCHRONIZE,&req));
    req.options=2;req.offset=disk_bytes[2]-1;req.length=1;
    assert(!ctl(DKIOCSYNCHRONIZE,&req));
    req.length=UINT64_MAX;assert(ctl(DKIOCSYNCHRONIZE,&req)==EINVAL);
    req.length=0;assert(!ctl(DKIOCSYNCHRONIZE,&req));
    req.offset=UINT64_MAX;assert(ctl(DKIOCSYNCHRONIZE,&req)==EINVAL);
    req.offset=0;req.options=4;assert(ctl(DKIOCSYNCHRONIZE,&req)==EINVAL);
    req.options=0;
    for (auto &byte:req.reserved0160) {
        byte=1;assert(ctl(DKIOCSYNCHRONIZE,&req)==EINVAL);byte=0;
    }
    assert(!reads && !writes && !nxPolicy.failed);
    memset(payload,0x5a,sizeof(payload));
    io(1,512,0,0,0);
    assert(reads==1 && writes==1 && !media[511] && media[512]==0x5a && !media[1024]);
    io(8,4096,B_FUA,0,0);
    assert(reads==1 && writes==2 && !ctl(DKIOCSYNCHRONIZE,&req));
    io(INT64_MAX,512,B_READ,EINVAL,512);
    io(-1,512,0,EINVAL,512);
    io(disk_bytes[2]/512,1,0,EINVAL,1);
    assert(reads==1 && writes==2);
    reset();failWrite=2;
    io(0,kDataMax+4096,B_FUA,EIO,4096);
    assert(nxPolicy.failed && !nxPolicy.writeCount && ctl(DKIOCSYNCHRONIZECACHE)==EIO);
    io(0,4096,0,EIO,4096);assert(writes==2);
    reset();failRead=2;
    io(0,kDataMax+512,B_READ,EIO,512);
    assert(nxPolicy.failed && ctl(DKIOCSYNCHRONIZE,&req)==EIO);
    reset();failRead=1;
    io(0,512,0,EIO,512);assert(!writes);
    reset();mapError=ENOMEM;io(0,4096,0,ENOMEM,4096);assert(!writes);
    mapError=0;unmapError=EIO;io(0,4096,0,EIO,0);assert(writes==1);
    for (auto p:{&gOutstanding,&doorbell,&interrupts}) {
        reset();*p=kUfsFatalStatus;
        assert(ctl(DKIOCSYNCHRONIZE,&req)==EIO && nxPolicy.failed);
        *p=0;assert(ctl(DKIOCSYNCHRONIZECACHE)==EIO);
        io(0,4096,0,EIO,4096);assert(!writes);
    }
    reset();nx769j_resident_page.stop=1;assert(ctl(DKIOCSYNCHRONIZECACHE)==EIO);
    reset();gHost.poisoned=true;assert(ctl(DKIOCSYNCHRONIZECACHE)==EIO);
    reset();nxPolicy.writeCount=1;assert(ctl(DKIOCSYNCHRONIZECACHE)==EIO);
    reset();
    owner_mode=3;
    nxPolicy.hfs=true;
    disk_bytes[2]=NX_HFS_BYTES;
    assert(!disk_open(2,FWRITE,0,nullptr) && disk_open(1,FWRITE,0,nullptr)==EROFS);
    assert(!ctl(DKIOCGETBLOCKCOUNT,&count) && count==NX_HFS_BLOCKS);
    assert(!nx769j_owner_transfer(0,512,payload,1) && !writes);
    assert(!ctl(DKIOCGETFEATURES,&features) && features==3);
    size=512;
    assert(!ctl(DKIOCSETBLOCKSIZE,&size));
    assert(!ctl(DKIOCGETBLOCKCOUNT,&count) && count==NX_HFS_BLOCKS*8);
    memset(media,0,sizeof(media));
    memset(payload,0xa6,512);
    io(7,512,B_FUA,0,0);
    assert(reads==1 && writes==1 && media[3584]==0xa6 && !media[3583] && !media[4096]);
    io(count-1,513,B_FUA,EINVAL,513);
    size=4096;
    assert(!ctl(DKIOCSETBLOCKSIZE,&size));
    io(NX_HFS_BLOCKS,4096,B_READ,EINVAL,4096);
    assert(!ctl(DKIOCSYNCHRONIZECACHE) && reads==1 && writes==1);
    failWrite=2;
    io(1,4096,B_FUA,EIO,4096);
    assert(ctl(DKIOCSYNCHRONIZECACHE)==EIO && nxPolicy.failed);
    puts("PASS resident FUA, synchronization, geometry, residuals and fail-closed errors");
#endif
}
