// SPDX-License-Identifier: BSD-2-Clause-Patent
// The host harness supplies MMIO, two images, virtual time and a real mutex.
// The staged transport, paired read, admission and shutdown code are unchanged.
#include <atomic>
#include <cassert>
#include <cerrno>
#include <cstdarg>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <thread>
#include <vector>
#include "Bridge.h"
#include "Nx769jResidentUfs.h"
#include "Nx769jUfsShutdown.h"
#include "Nx769jUfsAdapter.h"
#include "verified_root.h"

static nx_ufs::Policy nxPolicy;
constexpr unsigned kIOReturnNotPermitted=0xe00002e2;
#include "RootCommands.h"
static unsigned rows,reservations,refuse;
static struct {unsigned pairs,singles,serial;} report[2];
static void IOLog(const char *format,...) {
    if (!strstr(format,"NX769J ROOTTABLE volume=")) return;
    va_list ap;
    va_start(ap,format);
    const unsigned volume=va_arg(ap,unsigned);
    assert(volume==rows && rows<2);
    report[rows++]={va_arg(ap,unsigned),va_arg(ap,unsigned),va_arg(ap,unsigned)};
    va_end(ap);
}
// Drop one nonblocking reservation, then let subsequent attempts succeed.
static bool IOLockTryLock(IOLock *lock) {
    return ++reservations!=refuse && IOLockTryLock(static_cast<void *>(lock));
}
static void absolutetime_to_nanoseconds(uint64_t ticks,uint64_t *ns) {*ns=ticks*1000;}
#include "Owner.h"
static std::mutex nx_disk_lock;
static std::atomic<unsigned> attempts;
static void lck_mtx_lock(std::mutex *m) {++attempts;m->lock();}
static void lck_mtx_unlock(std::mutex *m) {m->unlock();}
static int owner_mode;
extern "C" {
struct nx_resident_page nx769j_resident_page;
#include "Disk.h"
extern const struct vr_crypto vr_xnu_crypto;
int nx769j_pack_storage_quiesce(void *,unsigned,uint64_t);
int nx769j_resident_ufs_open() {abort();}
int nx769j_resident_verify_manifest(const uint8_t *) {abort();}
}

static constexpr size_t header=VR_HEADER_BYTES+VR_SIGNATURE_BYTES;
static constexpr uint64_t nxRootBytes[2]={10223616000ULL,6023020544ULL};
static constexpr uint64_t nxTableStart[2]={16247685120ULL,16328425472ULL};
static uint8_t nxRootUuid[2][16],verified_root_key[VR_KEY_BYTES],pages[2][4096];
static struct {uint8_t manifest[header];} verified_root_policies[2];
static vr_view views[2];
static uint8_t *envelopes[2];
static std::vector<uint8_t> media[2];
static bool online;
static unsigned publications,allocations;
static void *IOMallocData(size_t n) {++allocations;return malloc(n);}
static void IOFreeData(void *p,size_t n) {assert(allocations);--allocations;free(p);}
static int nx769j_publish_disks(const uint64_t *sizes) {
    assert(sizes==nxRootBytes && !publications && !online && !gOutstanding);
    for(unsigned i=0;i<2;i++) {
        assert(views[i].hashes==envelopes[i]+header);
        assert(!memcmp(views[i].hashes,media[i].data(),media[i].size()));
        assert(vr_verify_block(&views[i],0,pages[i],4096,&vr_xnu_crypto)==VR_OK);
    }
    ++publications;return 1;
}
static void nx769j_resident_driver_pack_report() {assert(online && publications);}
#include "serial.h"
#include "paired.h"
extern "C" int nx769j_resident_publish() {return paired_publish();}

enum Mode {Normal,DeclineSecond,ShortRoot,CorruptFirst,CorruptSecond,CorruptTail,TagError,LostPair,LostSingle,
           StopRead,StopWrite,StopBusy,StopStalledRead,StopStalledWrite};
static Mode mode;
static uint32_t pending,rings,peak;
static uint64_t ready[2],cursor[2],latency;
static std::atomic<uint64_t> micros;
static std::atomic<bool> issued;
alignas(4096) static uint8_t list[4096],dma[kDmaBytes],stage[kDataMax],data[4096];

static void complete(unsigned i) {
    const UfsSlot slot=ufsSlot(i);
    if (!(pending&slot.bit) || micros<ready[i]) return;
    const uint8_t *cmd=dma+ufsSlotUcdOffset(i);
    uint8_t *rsp=dma+ufsSlotUcdOffset(i)+kRspOffset;
    rsp[0]=0x21;rsp[3]=slot.entry;
    if (mode==TagError && i==1) ++rsp[3];
    if (mode==StopBusy && rings<=50) rsp[7]=rings%2?0x08:0x28;
    if (mode<StopRead) {
        assert(cmd[16]==0x28 && !cmd[17]);
        const uint64_t at=(loadBe32(cmd+18)-NX_UNIXNU_FIRST)*4096;
        const unsigned which=at>=nxTableStart[1];
        const size_t offset=at-nxTableStart[which], bytes=cmd[24]*4096;
        assert(offset<media[which].size() && bytes<=media[which].size()-offset);
        uint8_t *dst=dma+ufsSlotDataOffset(i);
        memcpy(dst,media[which].data()+offset,bytes);
        if ((mode==CorruptFirst && !which && !offset) ||
            (mode==CorruptSecond && which && offset==kDataMax) ||
            (mode==CorruptTail && !which && bytes<kDataMax)) dst[bytes-1]^=1;
    }
    slot.utrd[8]=0;
    pending&=~slot.bit;
}
static uint64_t controller(unsigned op,uint64_t offset,uint64_t value,void *bytes) {
    if (op==4) return micros;
    if (op==5) {
        // Fast-forward only normal 2 us poll intervals. Keep BUSY pacing.
        micros+=value==2 && (mode>=StopRead || mode==LostPair || mode==LostSingle) ? 1000 : value;
        return 0;
    }
    if (op==2 || op==3) {
        assert(offset>=gHost.phys && offset-gHost.phys+value<=sizeof(dma));
        auto *device=dma+(offset-gHost.phys);
        if (op==2) memcpy(device,bytes,value);
        else memcpy(bytes,device,value);
        return 0;
    }
    if (offset==0x20) return 0;
    assert(offset==0x58);
    if (!op) {complete(1);complete(0);return pending;}
    assert(op==1 && (value==1 || value==2) && !(pending&value));
    const unsigned i=unsigned(value-1);
    const uint8_t *cmd=dma+ufsSlotUcdOffset(i);
    const uint64_t lba=loadBe32(cmd+18);
    const unsigned direction=cmd[16]==0x28 ? 2 : 1;
    assert(nxPolicy.allows(cmd,direction,cmd[24]*4096,ufsSlot(i).entry));
    assert(cmd[2]==0 && cmd[24] && cmd[24]<=32);
    ++rings;
    if (mode<StopRead) {
        const uint64_t at=(lba-NX_UNIXNU_FIRST)*4096;
        const unsigned which=at>=nxTableStart[1];
        assert(direction==2 && lba>=NX_UNIXNU_FIRST && lba+cmd[24]<=NX_UNIXNU_FIRST+nxPolicy.rootBlocks);
        assert(at==nxTableStart[which]+cursor[which]);
        cursor[which]+=cmd[24]*4096;
        assert(cursor[which]<=media[which].size());
    } else {
        assert(i==0 && cmd[24]==1);
        if (mode==StopRead || mode==StopStalledRead)
            assert(direction==2 && lba==NX_HFS_FIRST);
        else
            assert(cmd[16]==0x2a && cmd[17]==8 && lba==NX_HFS_FIRST && nxPolicy.writeCount==1);
    }
    pending|=value;
    if (pending==3) peak=2;
    ready[i]=micros+latency;
    if ((mode==LostPair && i==1) || (mode==LostSingle && cmd[24]<32) ||
        mode==StopStalledRead || mode==StopStalledWrite) ready[i]=UINT64_MAX;
    if (mode>=StopRead && rings==1) {
        issued=true;
        while (attempts<2) std::this_thread::yield();
    }
    return 0;
}

static void reset(Mode test,unsigned slots,uint64_t us) {
    mode=test;callback=controller;micros=0;issued=false;attempts=0;
    rows=reservations=0;refuse=test==DeclineSecond?2:0;
    latency=us;pending=rings=peak=0;cursor[0]=cursor[1]=0;
    nxPolicy={};nxPolicy.rootBlocks=3997952;
    if(test==ShortRoot) nxPolicy.rootBlocks=nxTableStart[0]/4096+63;
    nxHostOnline=true;nxStage=stage;nxShutdownState=0;
    disk_stopped=0;owner_mode=3;
    nx769j_resident_page.online=2;nx769j_resident_page.blocks=NX_UNIXNU_BLOCKS;
    gHost={memory,0x800000000ULL,true,false,0,nullptr,kDmaBytes};
    gOutstanding=0;gSlotsBusy=0;gSlotsPeak=0;gHostPanic=false;gZeroCopy=false;
    gSlotWaitHead=nullptr;gStoreOpen=gLogOpen=false;
    hostSlotGeometryRegionA(slots);
    gListUncached=true;
    for (unsigned i=0;i<slots;i++)
        hostSlotGeometry(i,list+32*i,i,memory+ufsSlotUcdOffset(i),gHost.phys+ufsSlotUcdOffset(i),
                         memory+ufsSlotDataOffset(i),gHost.phys+ufsSlotDataOffset(i));
    hostSlotsInit(slots,reinterpret_cast<IOLock *>(memory));
}
static void tables(Mode test,bool pair,unsigned slots,bool ok) {
    reset(test,slots,20);
    publications=0;online=false;
    assert(!allocations && !envelopes[0] && !envelopes[1]);
    assert((pair?paired_publish():serial_publish())==ok);
    assert(publications==unsigned(ok) && online==ok && !nxPolicy.writeCount);
    if(ok) {
        assert(rings==969 && !gOutstanding && allocations==2);
        assert(cursor[0]==media[0].size() && cursor[1]==media[1].size());
        const bool parallel=pair && slots>2;
        assert(attempts==(test==DeclineSecond?790u:parallel?486u:pair?971u:969u));
        assert(peak==(parallel?2u:0u));
        assert(rows==(pair?2u:0u));
        if (pair) {
            const unsigned os=test==DeclineSecond?1:parallel?304:0;
            const unsigned system=parallel?179:0;
            assert(report[0].pairs==os && report[0].singles==610-2*os && report[0].serial==(os!=304));
            assert(report[1].pairs==system && report[1].singles==359-2*system && report[1].serial==!parallel);
        }
        printf("tables slots=%u paired=%u commands=%u locks=%u synthetic_us=%llu\n",slots,pair,rings,
               attempts.load(),(unsigned long long)micros.load());
        for(unsigned i=0;i<2;i++) {
            IOFreeData(envelopes[i],media[i].size()+header);
            envelopes[i]=nullptr;views[i]={};
        }
    } else {
        assert(!allocations && !envelopes[0] && !envelopes[1]);
        if(test==ShortRoot) assert(!rows && !reservations && !rings && attempts==1);
        if(test==LostPair || test==LostSingle)
            assert(gHost.poisoned && !gHost.ready && gOutstanding && pending);
        if(test==TagError || test==LostPair) assert(rings==2 && attempts==1);
    }
}

static bool released;
static int start(void *,unsigned,uint64_t) {return 1;}
static int release(void *,unsigned,uint64_t) {assert(!pending && !gOutstanding);released=true;return 1;}
static uint64_t now(void *) {return micros.load()/1000;}
static void stop(Mode test,uint64_t us,uint64_t elapsed,bool timely,bool stalled) {
    reset(test,8,us);
    assert(hostStoreOpen(NX_HFS_FIRST,NX_HFS_BLOCKS));
    nxPolicy.probeData=nxPolicy.hfs=nxPolicy.writable=true;
    nx_shutdown_admit_locked();released=false;
    const nx_driver_definition defs[]={{"memory",0,0},{"storage",1,0}};
    const nx_driver_ops ops[]={{start,release,nullptr},{start,nx769j_pack_storage_quiesce,nullptr}};
    nx_driver_manager manager{};
    assert(nx_driver_manager_init(&manager,defs,ops,2,{now,nullptr,nullptr})==NX_DRIVER_OK);
    assert(nx_driver_start(&manager,2,5000)==NX_DRIVER_OK);
    nx_driver_result result=NX_DRIVER_INVALID;
    std::thread worker([&] {
        while (!issued) std::this_thread::yield();
        result=nx_driver_stop(&manager,5000);
    });
    lck_mtx_lock(&nx_disk_lock);
    const bool write=test!=StopRead && test!=StopStalledRead;
    const size_t bytes=nx769j_owner_transfer_bytes(0,4096,data,write);
    assert(bytes==(stalled?0u:4096u) && !released && !disk_stopped);
    lck_mtx_unlock(&nx_disk_lock);
    worker.join();
    const uint32_t state=nx769j_ufs_shutdown_state();
    assert(micros==elapsed && rings==(test==StopBusy?51u:1u));
    assert(result==(timely?NX_DRIVER_OK:NX_DRIVER_DIRTY) && released==timely);
    assert(manager.dirty==(timely?0u:2u) && manager.active==(timely?0u:3u));
    if(stalled) {
        assert(gOutstanding && gHost.poisoned && !gHost.ready && (state&NX_UFS_HW_ERROR));
        assert(!(state&(NX_UFS_DRAIN_OK|NX_UFS_PERSIST_ELIGIBLE)));
    } else {
        assert(!gOutstanding && (state&NX_UFS_DRAIN_OK));
        if (write) assert(state==0x1e5b);
    }
    printf("stop op=%s commands=%u virtual_us=%llu manager=%s pending=%x eligibility=%u\n",
           write?"FUA":"READ",rings,(unsigned long long)micros.load(),timely?"OK":"DIRTY",
           unsigned(gOutstanding),unsigned(!!(state&NX_UFS_PERSIST_ELIGIBLE)));
}
static void load(const char *path,void *dst,size_t bytes) {
    FILE *file=fopen(path,"rb");
    assert(file && fread(dst,1,bytes,file)==bytes && fgetc(file)==EOF);
    fclose(file);
}
int main() {
    load("anchor.bin",verified_root_key,sizeof(verified_root_key));
    for(unsigned i=0;i<2;i++) {
        memset(nxRootUuid[i],i+1,16);
        media[i].resize(nxRootBytes[i]/4096*32);
        load(i?"table1.bin":"table0.bin",media[i].data(),media[i].size());
        load(i?"policy1.bin":"policy0.bin",verified_root_policies[i].manifest,header);
        load(i?"page1.bin":"page0.bin",pages[i],4096);
    }
    tables(Normal,false,8,true);tables(Normal,true,8,true);tables(Normal,true,1,true);
    tables(DeclineSecond,true,8,true);
    for(Mode test:{ShortRoot,CorruptFirst,CorruptSecond,CorruptTail,TagError,LostPair,LostSingle})
        tables(test,true,8,false);
    verified_root_policies[0].manifest[160]^=1;
    tables(Normal,true,8,false);
    verified_root_policies[0].manifest[160]^=1;
    nxRootUuid[1][0]^=1;
    tables(Normal,true,8,false);
    stop(StopRead,1000,1000,true,false);
    stop(StopWrite,4999000,4999000,true,false);
    stop(StopWrite,5000000,5000000,false,false);
    stop(StopBusy,100000,5146750,false,false);
    stop(StopStalledRead,0,10000000,false,true);
    stop(StopStalledWrite,0,15000000,false,true);
    puts("PASS 13 signed-table cases and 6 stop cases");
}
