// SPDX-License-Identifier: BSD-2-Clause-Patent
// The loader can only return untrusted bytes. Authenticate both complete hash
// tables once, then verify every data block before the BSD strategy sees it.
#include <IOKit/IOLib.h>
#include <mach/mach_time.h>
#include <libkern/crypto/sha2.h>
#include <sys/types.h>
#include <sys/param.h>
#include <pexpert/device_tree.h>
#include <pexpert/pexpert.h>
#include <pexpert/arm64/boot.h>
#include <machine/machine_routines.h>
#include "Nx769jRootPolicy.h"
#include "Nx769jDriverPack.h"

#if defined(NX769J_MANIFEST_SHA384) && NX769J_MANIFEST_SHA384
#include "Nx769jManifestSha384.inc"
#endif

#if defined(NX769J_ROOT_VERIFY_PAIR) && NX769J_ROOT_VERIFY_PAIR
#if NX769J_ROOT_VERIFY_PAIR != 1 || !NX769J_UFS_ROOT_PAIR || !NX769J_RESIDENT_SHA2
#error "Parallel root verification requires paired reads and the resident SHA2 adapter"
#endif
#include <kern/sched_prim.h>
#include <sys/proc.h>
#endif

extern "C" int nx769j_resident_read(uint64_t,unsigned,void *);
extern "C" int nx769j_publish_disks(const uint64_t *);
extern "C" dev_t nx769j_resident_device(unsigned);
static struct vr_view views[2];
static uint8_t *envelopes[2];
static bool online;
static unsigned mounted;
extern "C" void nx769j_resident_driver_pack_report(void);
extern "C" uint32_t nx769j_resident_driver_pack_mask(void);
extern "C" int nx769j_resident_driver_pack_definitions(const void **, unsigned *);
extern "C" unsigned char nx769j_pack_data_slot[];
extern "C" const unsigned char nx769j_pack_text_slot[];
struct nx_driver_definition_abi { const char *name; uint32_t dependencies; uint32_t stages; };
extern "C" const struct nx_driver_definition_abi nx769j_driver_definitions[];
extern "C" const unsigned nx769j_driver_count;
struct nx_pack_slot_abi { uint32_t text_offset, text_bytes, data_offset, data_bytes; };
extern "C" const struct nx_pack_slot_abi nx769j_pack_slots[];
static constexpr size_t header=VR_HEADER_BYTES+VR_SIGNATURE_BYTES;

extern "C" int nx769j_resident_verify_manifest(const uint8_t *block)
{
    uint8_t digest[32]={};
    return block && native_source_root_policies_load() &&
        vr_xnu_crypto.sha256(block,4096,digest) && !memcmp(digest,nxRootManifest,sizeof(digest));
}

extern "C" int nx769j_resident_publish(void)
{
    if (online || envelopes[0] || envelopes[1]) return 0;
    for (unsigned i=0;i<2;++i) {
        const size_t table=nxRootBytes[i]/4096*32;
        const size_t size=header+table;
        uint8_t *data=static_cast<uint8_t *>(IOMallocData(size));
        if (!data) goto fail;
        envelopes[i]=data;
        memcpy(data,verified_root_policies[i].manifest,header);
        for (size_t at=0;at<table;) {
            unsigned count=(unsigned)((table-at)/4096);
            if (count>32) count=32;
            if (!count || nx769j_resident_read((nxTableStart[i]+at)/4096,count,data+header+at)) goto fail;
            at+=count*4096;
        }
        if (vr_open(data,size,verified_root_key,1,&vr_xnu_crypto,&views[i])!=VR_OK ||
            views[i].image_bytes!=nxRootBytes[i] || memcmp(views[i].volume_uuid,nxRootUuid[i],16)) goto fail;
    }
    if (!nx769j_publish_disks(nxRootBytes)) goto fail;
    __atomic_store_n(&online,true,__ATOMIC_RELEASE);
    nx769j_resident_driver_pack_report();
    return 1;
fail:
    for (unsigned i=0;i<2;++i) {
        if (envelopes[i]) IOFreeData(envelopes[i],header+nxRootBytes[i]/4096*32);
        envelopes[i]=nullptr;views[i]={};
    }
    return 0;
}

#if defined(NX769J_RESIDENT_SHA2) && NX769J_RESIDENT_SHA2
extern "C" int nx769j_try_sha256(const void *, size_t, uint8_t *);
extern "C" void nx769j_sha2_report(void);

static int nx_page_sha256(const void *data, size_t n, uint8_t digest[32])
{
    if (n == VR_BLOCK_BYTES && nx769j_try_sha256(data,n,digest)) return 1;
    return vr_xnu_crypto.sha256(data,n,digest);
}
// This adapter is exclusively for vr_verify_block. Manifests, signatures
// and the two full tables still use the complete original vr_xnu_crypto.
static const struct vr_crypto nx_page_crypto = {nx_page_sha256, nullptr};
#endif

#if defined(NX769J_RESIDENT_CS_STATS) && NX769J_RESIDENT_CS_STATS
extern "C" {
extern uint64_t cs_native4k_read_ticks,cs_native4k_hash_ticks,cs_native4k_bytes;
extern unsigned long cs_native4k_full_blocks,cs_native4k_page_checks,cs_native4k_ready_blobs;
}
#endif

#if defined(NX769J_ROOT_VERIFY_PAIR) && NX769J_ROOT_VERIFY_PAIR
static struct {
    uint64_t pairs,helped,errors,ticks,overlap;
} root_checks;
#endif

// Cumulative worker time includes contention for nx_disk_lock. Parallel
// requests overlap, so these totals are not boot wall time.
static void report_root_io(unsigned index,uint64_t start,uint64_t readTime,uint64_t verifyTime,
    uint64_t blocks,bool ok)
{
    static uint64_t requests,failed[2],totalBlocks[2],readTicks,verifyTicks,elapsedTicks;
    static uint64_t nextReport;
    const uint64_t now=mach_absolute_time();
    __atomic_fetch_add(&requests,1,__ATOMIC_RELAXED);
    if (!ok) __atomic_fetch_add(&failed[index],1,__ATOMIC_RELAXED);
    __atomic_fetch_add(&totalBlocks[index],blocks,__ATOMIC_RELAXED);
    __atomic_fetch_add(&readTicks,readTime,__ATOMIC_RELAXED);
    __atomic_fetch_add(&verifyTicks,verifyTime,__ATOMIC_RELAXED);
    __atomic_fetch_add(&elapsedTicks,now-start,__ATOMIC_RELAXED);
    uint64_t due=__atomic_load_n(&nextReport,__ATOMIC_RELAXED);
    if (now<due) return;
    uint64_t interval;
    nanoseconds_to_absolutetime(5000000000ULL,&interval);
    if (!__atomic_compare_exchange_n(&nextReport,&due,now+interval,false,
            __ATOMIC_RELAXED,__ATOMIC_RELAXED)) return;
    auto ms=[](uint64_t *ticks) {
        uint64_t ns;
        absolutetime_to_nanoseconds(__atomic_load_n(ticks,__ATOMIC_RELAXED),&ns);
        return (unsigned long long)(ns/1000000);
    };
    // Sample after releasing the disk lock. The counts can advance independently.
    const unsigned long long n=__atomic_load_n(&requests,__ATOMIC_RELAXED);
    const unsigned long long b0=__atomic_load_n(&totalBlocks[0],__ATOMIC_RELAXED);
    const unsigned long long b1=__atomic_load_n(&totalBlocks[1],__ATOMIC_RELAXED);
    const unsigned long long f0=__atomic_load_n(&failed[0],__ATOMIC_RELAXED);
    const unsigned long long f1=__atomic_load_n(&failed[1],__ATOMIC_RELAXED);
#if defined(NX769J_RESIDENT_CS_STATS) && NX769J_RESIDENT_CS_STATS
    // vn_rdwr includes root I/O. Bytes count requested chunks, even on error.
    const unsigned long long bytes=__atomic_load_n(&cs_native4k_bytes,__ATOMIC_RELAXED);
    const auto csRead=ms(&cs_native4k_read_ticks),csHash=ms(&cs_native4k_hash_ticks);
    const unsigned long full=__atomic_load_n(&cs_native4k_full_blocks,__ATOMIC_RELAXED);
    const unsigned long checks=__atomic_load_n(&cs_native4k_page_checks,__ATOMIC_RELAXED);
    const unsigned long ready=__atomic_load_n(&cs_native4k_ready_blobs,__ATOMIC_RELAXED);
#endif
    IOLog("NX769J ROOTIO n=%llu blocks=%llu read_ms=%llu verify_ms=%llu total_ms=%llu failed=%llu\n",
        n,b0+b1,ms(&readTicks),ms(&verifyTicks),ms(&elapsedTicks),f0+f1);
#if defined(NX769J_ROOT_VERIFY_PAIR) && NX769J_ROOT_VERIFY_PAIR
    IOLog("NX769J ROOTVERIFY pairs=%llu helped=%llu errors=%llu wall_ms=%llu overlap_ms=%llu\n",
        (unsigned long long)__atomic_load_n(&root_checks.pairs,__ATOMIC_RELAXED),
        (unsigned long long)__atomic_load_n(&root_checks.helped,__ATOMIC_RELAXED),
        (unsigned long long)__atomic_load_n(&root_checks.errors,__ATOMIC_RELAXED),
        ms(&root_checks.ticks),ms(&root_checks.overlap));
#endif
#if defined(NX769J_RESIDENT_SHA2) && NX769J_RESIDENT_SHA2
    nx769j_sha2_report();
#endif
#if defined(NX769J_RESIDENT_CS_STATS) && NX769J_RESIDENT_CS_STATS
    IOLog("NX769J ROOTVOL n=%llu blocks0=%llu blocks1=%llu failed0=%llu failed1=%llu\n",
        n,b0,b1,f0,f1);
    IOLog("NX769J CS4K n=%llu bytes=%llu read_ms=%llu hash_ms=%llu full_blocks=%lu page_checks=%lu ready_blobs=%lu\n",
        n,bytes,csRead,csHash,full,checks,ready);
#endif
}

// Report the first few failures immediately, even if no later request arrives.
// Only the allocation can be retried. Never accept a failed transfer or digest.
static void root_io_event(const char *stage,unsigned index,uint64_t block,
    unsigned count,int code)
{
    static unsigned reports;
    unsigned n=__atomic_fetch_add(&reports,1,__ATOMIC_RELAXED)+1;
    if (n<=16 || !(n&(n-1)))
        IOLog("NX769J ROOT_EVENT n=%u stage=%s volume=%u block=%llu count=%u code=%d\n",
            n,stage,index,(unsigned long long)block,count,code);
}

// Both halves of an optional paired read share this four-buffer CPU pool.
// The UFS owner keeps its own DMA slots. An empty pool never blocks allocation.
static constexpr size_t root_batch_bytes=32*VR_BLOCK_BYTES;
static uint8_t *root_idle[4];
static_assert(sizeof(root_idle)/sizeof(*root_idle)*root_batch_bytes<=512*1024,
    "Verified root scratch budget");

static uint8_t *root_scratch_take(void)
{
    for (auto &slot : root_idle) {
        if (!__atomic_load_n(&slot,__ATOMIC_RELAXED)) continue;
        // Only the exchange transfers ownership, including across CPUs.
        auto *p=__atomic_exchange_n(&slot,static_cast<uint8_t *>(nullptr),__ATOMIC_ACQUIRE);
        if (p) return p;
    }
    return nullptr;
}

static bool root_scratch_return(uint8_t *p)
{
    // An IOKit tracking header can push a full batch into an extra VM page.
    if (reinterpret_cast<uintptr_t>(p)%VR_BLOCK_BYTES) return false;
    // Keep no file contents, addresses or verification state between reads.
    memset(p,0,root_batch_bytes);
    for (auto &slot : root_idle) {
        uint8_t *empty=nullptr;
        if (__atomic_compare_exchange_n(&slot,&empty,p,false,__ATOMIC_RELEASE,__ATOMIC_RELAXED))
            return true;
    }
    return false;
}

struct root_verify_error { uint64_t block; int status; };

static bool root_verify_batch(unsigned index,uint64_t first,unsigned count,uint8_t *scratch,
                              root_verify_error *error=nullptr)
{
#if defined(NX769J_RESIDENT_SHA2) && NX769J_RESIDENT_SHA2
    auto &crypto = nx_page_crypto;
#else
    auto &crypto = vr_xnu_crypto;
#endif
    for (unsigned j=0;j<count;++j) {
        const int status=vr_verify_block(&views[index],first+j,scratch+j*4096,4096,&crypto);
        if (status!=VR_OK) {
            if (error) *error={first+j,status};
            else root_io_event("verify",index,first+j,1,status);
            return false;
        }
    }
    return true;
}

#if defined(NX769J_UFS_ROOT_PAIR) && NX769J_UFS_ROOT_PAIR == 1
extern "C" int nx769j_resident_read_pair(uint64_t block,void *out0,void *out1);
#endif

#if defined(NX769J_ROOT_VERIFY_PAIR) && NX769J_ROOT_VERIFY_PAIR
extern "C" int nx769j_boot_parallel(uint32_t,int (*)(void *,uint32_t,uint32_t),void *);
namespace {
constexpr unsigned root_half_pages=root_batch_bytes/VR_BLOCK_BYTES;
struct RootVerifyPair {
    unsigned index;
    uint64_t first;
    uint8_t *data[2];
    struct {
        root_verify_error error;
        uint64_t begin,end;
        bool valid,complete,helped;
    } result[2];
};

// Only private CPU buffers reach this leaf. It never submits I/O, takes
// a filesystem lock or waits for another pool job.
static int root_verify_half(void *arg,uint32_t item,uint32_t worker)
{
    if (item>=2 || worker>=2) return 1;
    auto &job=*static_cast<RootVerifyPair *>(arg);
    auto &result=job.result[item];
    result.begin=mach_absolute_time();
    result.valid=root_verify_batch(job.index,job.first+item*root_half_pages,root_half_pages,
                                   job.data[item],&result.error);
    result.end=mach_absolute_time();
    result.helped=worker!=0;
    result.complete=true;
    return 0;
}

// The transport has collected both commands and released nx_disk_lock.
// APFS lets the submitter run both items if no helper is available. Its
// synchronous join covers failures and the lifetime of this stack job.
static bool root_verify_pair(unsigned index,uint64_t first,uint8_t *a,uint8_t *b)
{
    if (index!=1 || !preemption_enabled() || !ml_get_interrupts_enabled() ||
        ml_at_interrupt_context() || proc_selfpid()!=1)
        return root_verify_batch(index,first,root_half_pages,a) &&
               root_verify_batch(index,first+root_half_pages,root_half_pages,b);
    RootVerifyPair job={index,first,{a,b},{}};
    const auto start=mach_absolute_time();
    const int status=nx769j_boot_parallel(2,root_verify_half,&job);
    __atomic_fetch_add(&root_checks.ticks,mach_absolute_time()-start,__ATOMIC_RELAXED);
    __atomic_fetch_add(&root_checks.pairs,1,__ATOMIC_RELAXED);
    const auto &lo=job.result[0], &hi=job.result[1];
    if (status || !lo.complete || !hi.complete) {
        __atomic_fetch_add(&root_checks.errors,1,__ATOMIC_RELAXED);
        root_io_event("verify-pool",index,first,2*root_half_pages,status ? status : -1);
        return false;
    }
    if (lo.helped || hi.helped) __atomic_fetch_add(&root_checks.helped,1,__ATOMIC_RELAXED);
    const auto begin=lo.begin>hi.begin ? lo.begin : hi.begin;
    const auto end=lo.end<hi.end ? lo.end : hi.end;
    if (end>begin) __atomic_fetch_add(&root_checks.overlap,end-begin,__ATOMIC_RELAXED);
    // Always report the lowest failed block, even if the upper half ran first.
    for (const auto &r : job.result) {
        if (!r.valid) {
            __atomic_fetch_add(&root_checks.errors,1,__ATOMIC_RELAXED);
            root_io_event("verify",index,r.error.block,1,r.error.status);
            return false;
        }
    }
    return true;
}
}
#endif

#if defined(NX769J_CS_SCRATCH) && NX769J_CS_SCRATCH
#if !NX769J_UFS_ROOT_PAIR || !NX769J_ROOT_VERIFY_PAIR
#error "Expected paired transport and verification"
#endif
extern "C" uint8_t *nx769j_cs_borrow(uint8_t *,uint64_t);
#endif
extern "C" int nx769j_verified_read(unsigned index,uint64_t offset,size_t len,uint8_t *dst)
{
    if (!__atomic_load_n(&online,__ATOMIC_ACQUIRE) || index>=2 || !dst ||
        offset>nxRootBytes[index] || len>nxRootBytes[index]-offset) return 0;
    if (!len) return 1;
    const uint64_t start=mach_absolute_time();
    uint64_t readTime=0,verifyTime=0,blocks=0;
    // Bound before rounding. A single aligned page needs 4 KiB, not 128 KiB.
    const size_t limit=root_batch_bytes;
    const size_t lead=offset%VR_BLOCK_BYTES;
    size_t capacity=len>=limit-lead ? limit :
        ((lead+len+VR_BLOCK_BYTES-1)/VR_BLOCK_BYTES)*VR_BLOCK_BYTES;
    const bool reuse=!lead && len==2*limit && !(reinterpret_cast<uintptr_t>(dst)%VR_BLOCK_BYTES);
#if defined(NX769J_CS_SCRATCH) && NX769J_CS_SCRATCH
    uint8_t *loan=(reuse && index==1 && preemption_enabled() && ml_get_interrupts_enabled() &&
        !ml_at_interrupt_context()) ? nx769j_cs_borrow(dst,offset) : nullptr;
#else
    uint8_t *loan=nullptr;
#endif
    uint8_t *scratch=loan ? loan : (reuse ? root_scratch_take() : nullptr);
    if (!scratch) scratch=static_cast<uint8_t *>(IOMallocData(capacity));
    if (!scratch && capacity>VR_BLOCK_BYTES) {
        const unsigned requested=(unsigned)(capacity/VR_BLOCK_BYTES);
        // Seven pages leave room for IOKit tracking in the arm64 32 KiB zone.
        if (requested>8) {
            capacity=7*VR_BLOCK_BYTES;
            scratch=static_cast<uint8_t *>(IOMallocData(capacity));
        }
        if (!scratch) {
            capacity=VR_BLOCK_BYTES;
            scratch=static_cast<uint8_t *>(IOMallocData(capacity));
        }
        if (scratch) root_io_event(capacity==VR_BLOCK_BYTES ? "page-fallback" : "batch-fallback",
            index,offset/VR_BLOCK_BYTES,requested,0);
    }
    if (!scratch) {
        root_io_event("allocation",index,offset/VR_BLOCK_BYTES,1,0);
        report_root_io(index,start,0,0,0,false);
        return 0;
    }
    bool ok=true;
#if defined(NX769J_UFS_ROOT_PAIR) && NX769J_UFS_ROOT_PAIR == 1
    if (reuse && capacity==limit) {
        uint8_t *second=loan ? loan+limit : root_scratch_take();
        if (!second) second=static_cast<uint8_t *>(IOMallocData(limit));
        if (second) {
            const uint64_t first=offset/VR_BLOCK_BYTES;
            constexpr unsigned half=root_batch_bytes/VR_BLOCK_BYTES;
            const uint64_t begin=mach_absolute_time();
            const int error=nx769j_resident_read_pair(nxRootStart[index]/VR_BLOCK_BYTES+first,
                                                      scratch,second);
            const uint64_t loaded=mach_absolute_time();
            readTime+=loaded-begin;
            // Only -1 guarantees that neither command was issued. All other
            // errors end this request without a serial retry or a partial copy.
            if (!error) {
                blocks=2*half;
#if defined(NX769J_ROOT_VERIFY_PAIR) && NX769J_ROOT_VERIFY_PAIR
                ok=root_verify_pair(index,first,scratch,second);
#else
                ok=root_verify_batch(index,first,half,scratch) &&
                   root_verify_batch(index,first+half,half,second);
#endif
                verifyTime+=mach_absolute_time()-loaded;
                if (ok) {
                    memcpy(dst,scratch,limit);
                    memcpy(dst+limit,second,limit);
                    len=0;
                }
            } else if (error!=-1) {
                root_io_event("transport",index,first,2*half,error);
                ok=false;
            }
            if (!loan && (!ok || !root_scratch_return(second))) IOFreeData(second,limit);
        }
    }
#endif
    while (len && ok) {
        uint64_t first=offset/4096;
        size_t skip=offset%4096;
        size_t take=len<capacity-skip?len:capacity-skip;
        unsigned count=(unsigned)((take+skip+4095)/4096);
        const uint64_t begin=mach_absolute_time();
        const int error=nx769j_resident_read(nxRootStart[index]/4096+first,count,scratch);
        const uint64_t loaded=mach_absolute_time();
        readTime+=loaded-begin;
        if (error) {
            root_io_event("transport",index,first,count,error);
            ok=false;break;
        }
        blocks+=count;
        ok=root_verify_batch(index,first,count,scratch);
        verifyTime+=mach_absolute_time()-loaded;
        if (!ok) break;
        memcpy(dst,scratch+skip,take);
        dst+=take;offset+=take;len-=take;
    }
    if (!loan && (!reuse || !ok || capacity!=limit || !root_scratch_return(scratch)))
        IOFreeData(scratch,capacity);
    report_root_io(index,start,readTime,verifyTime,blocks,ok);
    return ok;
}
extern "C" int nx769j_resident_volume_matches(dev_t dev,const uint8_t *uuid)
{
    if (!online || !uuid || dev==NODEV) return 0;
    for (unsigned i=0;i<2;++i)
        if (dev==nx769j_resident_device(i) && !memcmp(uuid,views[i].volume_uuid,16)) return 1;
    return 0;
}
extern "C" void nx769j_resident_mounted(dev_t dev,int active)
{
    for (unsigned i=0;i<2;++i) if (dev!=NODEV && dev==nx769j_resident_device(i)) {
        if (active) __atomic_fetch_or(&mounted,1u<<i,__ATOMIC_RELEASE);
        else __atomic_fetch_and(&mounted,~(1u<<i),__ATOMIC_RELEASE);
    }
}
extern "C" int native_verified_block_root_authorized(dev_t dev)
{
    if (!online || dev==NODEV) return 0;
    unsigned mask=__atomic_load_n(&mounted,__ATOMIC_ACQUIRE);
    return ((mask&1) && dev==nx769j_resident_device(0)) ||
           ((mask&3)==3 && dev==nx769j_resident_device(1));
}
extern "C" int native_verified_block_volume_device(const char *uuid,dev_t *dev,char *path,size_t size)
{
    if (!online || !uuid || !path || !dev || !size) return 0;
    *dev=NODEV;path[0]=0;
    for (unsigned i=0;i<2;++i) {
        if (strcmp(uuid,nxRootUuidString[i])) continue;
        const char *name=i?"/dev/nxsystem":"/dev/nxos";
        if (strlcpy(path,name,size)>=size) return 0;
        *dev=nx769j_resident_device(i);
        return *dev!=NODEV;
    }
    return 0;
}
extern "C" int native_verified_block_manifest_sha384(dev_t dev,const char *uuid,uint8_t digest[48])
{
    if (!digest) return 0;
    bzero(digest,48);
    if (!uuid || !native_verified_block_root_authorized(dev)) return 0;
    unsigned i=dev==nx769j_resident_device(0)?0:1;
    if (strcmp(uuid,nxRootUuidString[i])) return 0;
#if defined(NX769J_MANIFEST_SHA384) && NX769J_MANIFEST_SHA384
    nx_manifest_sha384(i,envelopes[i],header+views[i].block_count*32,digest);
#else
    SHA384_CTX ctx;
    SHA384_Init(&ctx);
    SHA384_Update(&ctx,envelopes[i],header+views[i].block_count*32);
    SHA384_Final(digest,&ctx);
#endif
    return 1;
}

static int payload(const char *name,const uint8_t **out,uint64_t *length,
                   uint64_t limit,const uint8_t expected[32]) {
    if (!out || !length || !PE_state.bootArgs) return 0;
    *out=nullptr;*length=0;
    const auto *args=static_cast<const boot_args *>(PE_state.bootArgs);
    DTEntry map=nullptr;
    const void *value=nullptr;
    unsigned bytes=0;
    if (SecureDTLookupEntry(nullptr,"/chosen/memory-map",&map)!=kSuccess ||
        SecureDTGetProperty(map,name,&value,&bytes)!=kSuccess || !value || bytes!=16) return 0;
    uint64_t range[2];
    memcpy(range,value,sizeof(range));
    if (!range[1] || range[1]>limit || range[0]<args->physBase || (range[0]&4095) ||
        range[0]>=args->topOfKernelData || range[1]>args->topOfKernelData-range[0]) return 0;
    auto data=reinterpret_cast<const uint8_t *>(ml_static_ptovirt(range[0]));
    uint8_t digest[32];
    if (!data || !vr_xnu_crypto.sha256(data,range[1],digest) || memcmp(expected,digest,32)) return 0;
    *out=data;*length=range[1];return 1;
}
static uint32_t nx_driver_pack_crc32(const uint8_t *data,size_t bytes) {
    uint32_t crc=~0u;
    while (bytes--) {
        crc^=*data++;
        for (unsigned bit=0;bit<8;++bit) crc=(crc>>1)^(0xedb88320u & (0u-(crc&1u)));
    }
    return ~crc;
}
extern "C" int nx769j_resident_driver_pack(const uint8_t **out,uint64_t *length) {
    if (!out || !length || !PE_state.bootArgs) return 0;
    *out=nullptr;*length=0;
    const auto *args=static_cast<const boot_args *>(PE_state.bootArgs);
    DTEntry map=nullptr; const void *value=nullptr; unsigned bytes=0;
    if (SecureDTLookupEntry(nullptr,"/chosen/memory-map",&map)!=kSuccess ||
        SecureDTGetProperty(map,"DriverPack",&value,&bytes)!=kSuccess || !value || bytes!=16) return 0;
    uint64_t range[2]; memcpy(range,value,sizeof(range));
    if (!range[1] || range[1]>(64ULL<<20) || range[0]<args->physBase || (range[0]&4095) ||
        range[0]>=args->topOfKernelData || range[1]>args->topOfKernelData-range[0]) return 0;
    const auto *data=reinterpret_cast<const uint8_t *>(ml_static_ptovirt(range[0]));
    struct nx_driver_pack_view view;
    struct nx_driver_manifest_view manifest;
    if (!data || !nx_driver_pack_view_init(data,(size_t)range[1],&view)) return 0;
    if (!nx_driver_manifest_view_init(view.manifest,view.header->manifest_bytes,&manifest)) {
        for (uint32_t i=0;i<view.header->manifest_bytes;++i) if (!view.manifest[i]) return 0;
    }
    if (nx_driver_pack_crc32(view.payload,view.header->payload_bytes)!=view.header->payload_crc32) return 0;
    *out=data;*length=range[1];return 1;
}
static int nx_driver_name_equal(const char *a,const char *b) {
    while (*a && *a==*b) { ++a; ++b; }
    return *a==*b;
}
static int pack_module_index(const struct nx_driver_manifest_view *manifest,const char *name) {
    for (unsigned i=0;i<manifest->header->module_count;++i) {
        const char *a=manifest->modules[i].name,*b=name;
        while (*a && *a==*b) { ++a; ++b; }
        if (!*a && !*b) return (int)i;
    }
    return -1;
}
static int install_pack_ops(const struct nx_driver_manifest_view *manifest,
                            const uint8_t *payload,size_t bytes) {
    struct nx_driver_bundle_view bundle;
    if (!manifest || !nx_driver_bundle_view_init(payload,bytes,&bundle)) return 0;
    uint32_t seen=0;
    for (unsigned entry_index=0;entry_index<bundle.header->module_count;++entry_index) {
        const struct nx_driver_bundle_entry *entry=&bundle.entries[entry_index];
        struct nx_driver_image_view image;
        if (!nx_driver_image_view_init(bundle.data+entry->image_offset,entry->image_bytes,&image)) return 0;
        const int index=pack_module_index(manifest,entry->name);
        if (index<0 || index>=32 || (seen&(1u<<index)) ||
            !(manifest->modules[index].flags&NX_DRIVER_MODULE_PACKED)) return 0;
        const struct nx_pack_slot_abi *slot=&nx769j_pack_slots[index];
        const uint64_t text_base=(uint64_t)(uintptr_t)&nx769j_pack_text_slot[0]+slot->text_offset;
        const uint64_t data_base=(uint64_t)(uintptr_t)&nx769j_pack_data_slot[0]+slot->data_offset;
        if (!slot->text_bytes || !slot->data_bytes || index*32u+24u>512u ||
            image.header->text_va!=text_base || image.header->text_bytes>slot->text_bytes ||
            image.header->data_va!=data_base ||
            (uint64_t)image.header->data_bytes+image.header->bss_bytes>slot->data_bytes) return 0;
        auto *words=reinterpret_cast<uint64_t *>(nx769j_pack_data_slot+index*32u);
        uint64_t advance_value=image.header->text_va+image.header->advance_offset;
        uint64_t quiesce_value=image.header->text_va+image.header->quiesce_offset;
        uint64_t modifier=0xfee3;
        asm volatile("pacia %0, %1" : "+r"(advance_value) : "r"(modifier));
        asm volatile("pacia %0, %1" : "+r"(quiesce_value) : "r"(modifier));
        words[0]=advance_value;
        words[1]=quiesce_value;
        words[2]=0;
        seen|=1u<<index;
    }
    for (unsigned i=0;i<manifest->header->module_count && i<32;++i) {
        const int packed=(manifest->modules[i].flags&NX_DRIVER_MODULE_PACKED)!=0;
        const int expected=nx769j_pack_slots[i].text_bytes && nx769j_pack_slots[i].data_bytes;
        if (packed!=expected || (packed && !(seen&(1u<<i)))) return 0;
    }
    return 1;
}
static struct nx_driver_definition_abi pack_definitions[32];
static int build_pack_definitions(uint32_t *mask_out) {
    const uint8_t *data=nullptr; uint64_t bytes=0; uint32_t mask=0, implemented=0;
    struct nx_driver_definition_abi temp[32];
    if (!mask_out || !nx769j_resident_driver_pack(&data,&bytes)) return 0;
    struct nx_driver_pack_view pack;
    struct nx_driver_manifest_view manifest;
    if (!nx_driver_pack_view_init(data,(size_t)bytes,&pack) ||
        !nx_driver_manifest_view_init(pack.manifest,pack.header->manifest_bytes,&manifest) ||
        manifest.header->module_count!=nx769j_driver_count ||
        !install_pack_ops(&manifest,pack.payload,pack.header->payload_bytes)) return 0;
    for (unsigned i=0;i<manifest.header->module_count;++i) {
        const auto *row=&manifest.modules[i];
        const auto *definition=&nx769j_driver_definitions[i];
        if (!nx_driver_name_equal(row->name,definition->name) ||
            row->dependency_mask!=definition->dependencies || row->stage_mask!=definition->stages) return 0;
        temp[i]={reinterpret_cast<const char *>(row->name),row->dependency_mask,row->stage_mask};
        if (row->flags & NX_DRIVER_MODULE_IMPLEMENTED) { mask|=1u<<i; ++implemented; }
    }
    if (implemented!=manifest.header->implemented_count) return 0;
    for (unsigned i=0;i<manifest.header->module_count;++i) pack_definitions[i]=temp[i];
    *mask_out=mask; return 1;
}
extern "C" int nx769j_resident_driver_pack_definitions(const void **out, unsigned *count) {
    uint32_t mask=0;
    if (!out || !count || !build_pack_definitions(&mask)) return 0;
    *out=pack_definitions; *count=nx769j_driver_count;
    printf("NX769J DRIVERPACK definitions=pack count=%u mask=0x%x\n",*count,mask);
    return 1;
}
extern "C" uint32_t nx769j_resident_driver_pack_mask(void) {
    uint32_t mask=0;
    return build_pack_definitions(&mask) ? mask : 0;
}
extern "C" void nx769j_resident_driver_pack_report(void) {
    const uint8_t *data=nullptr; uint64_t bytes=0;
    if (!nx769j_resident_driver_pack(&data,&bytes)) {
        printf("NX769J DRIVERPACK present=0\n"); return;
    }
    const auto *header=reinterpret_cast<const struct nx_driver_pack_header *>(data);
    struct nx_driver_manifest_view manifest;
    uint32_t mask=nx769j_resident_driver_pack_mask();
    unsigned modules=0,implemented=0;
    struct nx_driver_pack_view pack;
    if (nx_driver_pack_view_init(data,(size_t)bytes,&pack) &&
        nx_driver_manifest_view_init(pack.manifest,pack.header->manifest_bytes,&manifest)) {
        modules=manifest.header->module_count; implemented=manifest.header->implemented_count;
    }
    printf("NX769J DRIVERPACK present=1 abi=%u manifest=%u payload=%u crc32=%08x bytes=%llu modules=%u implemented=%u mask=0x%x\n",
           header->abi,header->manifest_bytes,header->payload_bytes,header->payload_crc32,
           (unsigned long long)bytes,modules,implemented,mask);
}
extern "C" int nx769j_resident_seed_bytes(const uint8_t **data,uint64_t *bytes) {
    static constexpr uint8_t pin[32]={0x61,0x6d,0xf8,0xf8,0x07,0x92,0x77,0xcd,0xac,0x6b,0x17,0x84,0xa6,0xe6,0xd9,0x49,0xaf,0xeb,0x78,0x38,0xf1,0xf1,0xfb,0x6f,0x61,0x46,0xf5,0x7a,0x25,0xaa,0xe8,0xfe};
    return payload("PackedRAMDisk",data,bytes,128ULL<<20,pin);
}
extern "C" int native_ram_block_gpu_addon(const uint8_t **data,uint64_t *bytes) {
#if defined(NX769J_TB_STACK)
#if NX769J_TB_STACK != 1 || !defined(NX769J_METAL_MAINLINE) || NX769J_METAL_MAINLINE != 1 || defined(NX769J_METAL_R272)
#error "Invalid TB710FU NativeMetal pairing"
#endif
    static constexpr uint8_t pin[32] = {
        0x0c,0x54,0x4f,0xb7,0x68,0x7e,0x3d,0xb2,0x96,0xa6,0xb3,0xab,0x81,0xa8,0xae,0x93,
        0xb0,0x47,0xc9,0x79,0x33,0x84,0x7d,0xc7,0x19,0x8f,0x17,0xba,0x78,0xcd,0x22,0x8f
    };
#else
#if defined(NX769J_METAL_MAINLINE)
#if NX769J_METAL_MAINLINE != 1 || defined(NX769J_METAL_R272)
#error "Conflicting NativeMetal profiles"
#endif
    static constexpr uint8_t pin[32] = {
        0xb3,0x46,0xa6,0x7a,0x90,0x53,0x65,0x76,0xfe,0xc8,0x1c,0x0b,0x6e,0xb3,0xea,0xa2,
        0x88,0x0a,0xa3,0xae,0xbe,0xd9,0x4f,0xba,0xa6,0x02,0x98,0x69,0x3b,0x3f,0x16,0x8e
    };
#elif !defined(NX769J_METAL_R272)
    static constexpr uint8_t pin[32]={0x6a,0xfc,0x59,0x5a,0xc1,0x2d,0x04,0x31,0xb5,0x87,0xcf,0xe2,0x98,0x43,0xfd,0xdf,0x00,0xec,0x34,0x8c,0x5b,0x9c,0x9f,0x53,0x15,0x33,0xb1,0xd3,0x88,0x66,0x7c,0xf6};
#elif NX769J_METAL_R272 == 1
    static constexpr uint8_t pin[32] = {
        0xd0,0x97,0x50,0x10,0xb3,0x55,0x93,0x9a,0x73,0x6b,0xcd,0x63,0x16,0xc9,0x9f,0x02,
        0x51,0x8b,0xd5,0x86,0xb2,0xd5,0x35,0xf0,0xa5,0xb4,0xce,0xfc,0xf1,0x70,0x1c,0x9d
    };
#else
#error "Invalid NativeMetal profile"
#endif
#endif
    return payload("GpuAddon",data,bytes,64ULL<<20,pin);
}
