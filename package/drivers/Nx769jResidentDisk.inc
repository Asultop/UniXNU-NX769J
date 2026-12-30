// SPDX-License-Identifier: BSD-2-Clause-Patent
// Two authenticated read-only disks plus an optional isolated OwnerData disk.
#include <sys/buf.h>
#include <sys/disk.h>
#include "../storage/Nx769jHfsWindow.h"
#include "../storage/Nx769jUfsShutdown.h"
static int disk_major=-1;
static uint64_t disk_bytes[3];
static uint32_t logical[3]={4096,4096,4096};
static int owner_mode;
extern int nx769j_owner_prepare(void);
extern uint64_t nx769j_owner_hfs_blocks(void);
extern int nx769j_owner_synchronize(void);
extern size_t nx769j_owner_transfer_bytes(uint64_t,size_t,void *,int);
extern int nx769j_ufs_drain(void);
int nx769j_resident_disk_stop(void);
int nx769j_resident_hfs_check(int (*active_locked)(void));
static int disk_stopped;
static int disk_available(void) {
    struct nx_resident_page *page=&nx769j_resident_page;
    return !disk_stopped && !__atomic_load_n(&page->stop,__ATOMIC_ACQUIRE) &&
        __atomic_load_n(&page->online,__ATOMIC_ACQUIRE)==2 && page->blocks==NX_UNIXNU_BLOCKS;
}
int nx769j_resident_disk_stop(void) {
    lck_mtx_lock(&nx_disk_lock);
    const uint32_t state=nx769j_ufs_shutdown_state();
    const int available=disk_available();
    disk_stopped=1;
    if (state&NX_UFS_DRAIN_DONE) {
        lck_mtx_unlock(&nx_disk_lock);
        return !!(state&NX_UFS_DRAIN_OK);
    }
    // HFSX can write its final header after the last explicit sync. Only
    // these two exact states have an unfenced write and no recorded fault.
    // The live admission query uses the held lock and performs no I/O.
    const uint32_t dirty=NX_UFS_ADMITTED|NX_UFS_HFSX|NX_UFS_WRITE_SEEN;
    if (available && owner_mode==3 &&
        (state==(dirty|NX_UFS_SHADOW) || state==(dirty|NX_UFS_PHYSICAL)) &&
        nx769j_owner_hfs_blocks()) {
        const int synced=nx769j_owner_synchronize();
        printf("NX769J UFS FINAL fence=1 sync_ok=%u sync_error=%u\n",
            (unsigned)!!synced,(unsigned)!synced);
    }
    // The transport records sync failures separately from controller drain.
    int ok=nx769j_ufs_drain();
    lck_mtx_unlock(&nx_disk_lock);
    return ok;
}
// The transport alone selects shadow mode. Check its state under the same
// mutex as strategy, synchronization and drain. No vnode work under the lock.
int nx769j_resident_hfs_check(int (*active_locked)(void)) {
    lck_mtx_lock(&nx_disk_lock);
    int ok=disk_available() && owner_mode==3 && active_locked && active_locked();
    lck_mtx_unlock(&nx_disk_lock);
    return ok;
}
static int disk_valid(unsigned i) {return i<2 || (i==2 && owner_mode>0);}
static int disk_writable(unsigned i) {return i==2 && (owner_mode==2 || owner_mode==3);}
extern int nx769j_verified_read(unsigned,uint64_t,size_t,uint8_t *);

dev_t nx769j_resident_device(unsigned index) {
    return disk_valid(index) && disk_major>=0 ? makedev(disk_major,index) : NODEV;
}
static int disk_open(dev_t dev,int flags,int type,struct proc *p) {
    if (!disk_valid(minor(dev)) || disk_major<0) return ENXIO;
    return (flags&FWRITE) && !disk_writable(minor(dev)) ? EROFS : 0;
}
static int disk_close(dev_t dev,int flags,int type,struct proc *p) {return 0;}
static int disk_size(dev_t dev) {
    if (!disk_valid(minor(dev))) return -1;
    return (int)(disk_bytes[minor(dev)]/512);
}
static int disk_ioctl(dev_t dev,u_long op,caddr_t data,int flags,struct proc *p) {
    unsigned i=minor(dev);
    if (!disk_valid(i)) return ENXIO;
    uint32_t size=__atomic_load_n(&logical[i],__ATOMIC_ACQUIRE);
    const uint64_t max_bytes=NX_READ_BLOCKS*NX_BLOCK_BYTES;
    // All three views share the same serialized UFS transport. Report the
    // per-command cap even when strategy splits a larger APFS request.
    // Root mappings never advertise writable features or write capacity.
    switch(op) {
    case DKIOCGETFEATURES:
        *(uint32_t *)data=disk_writable(i)?DK_FEATURE_FORCE_UNIT_ACCESS|DK_FEATURE_BARRIER:0;
        return 0;
    case DKIOCGETMAXBYTECOUNTREAD: case DKIOCGETMAXSEGMENTBYTECOUNTREAD:
        *(uint64_t *)data=max_bytes;return 0;
    case DKIOCGETMAXBYTECOUNTWRITE: case DKIOCGETMAXSEGMENTBYTECOUNTWRITE:
        *(uint64_t *)data=disk_writable(i)?max_bytes:0;return 0;
    case DKIOCGETMAXSEGMENTCOUNTREAD: case DKIOCGETMAXSEGMENTCOUNTWRITE:
        *(uint64_t *)data=0;return 0; // No separate scatter/gather limit.
    case DKIOCGETMINSEGMENTALIGNMENTBYTECOUNT: *(uint64_t *)data=1;return 0;
    case DKIOCGETCOMMANDPOOLSIZE: *(uint32_t *)data=1;return 0;
    case DKIOCISSOLIDSTATE: *(uint32_t *)data=1;return 0;
    case DKIOCISVIRTUAL:
        if (i!=2) return ENOTTY;
        *(uint32_t *)data=0;return 0;
    case DKIOCGETBLOCKSIZE: *(uint32_t *)data=size;return 0;
    case DKIOCSETBLOCKSIZE:
        size=*(uint32_t *)data;
        if (size<512 || size>4096 || (size&(size-1))) return EINVAL;
        __atomic_store_n(&logical[i],size,__ATOMIC_RELEASE);
        return 0;
    case DKIOCGETPHYSICALBLOCKSIZE: *(uint32_t *)data=4096;return 0;
    case DKIOCGETBLOCKCOUNT: *(uint64_t *)data=disk_bytes[i]/size;return 0;
    case DKIOCGETMAXBLOCKCOUNTREAD: *(uint64_t *)data=max_bytes/size;return 0;
    case DKIOCGETMAXBLOCKCOUNTWRITE: *(uint64_t *)data=disk_writable(i)?max_bytes/size:0;return 0;
    case DKIOCISWRITABLE: *(uint32_t *)data=disk_writable(i);return 0;
    case DKIOCSYNCHRONIZE: case DKIOCSYNCHRONIZECACHE: {
        if (i!=2) return ENOTTY;
        if (op==DKIOCSYNCHRONIZE) {
            dk_synchronize_t request;
            if (!data) return EINVAL;
            memcpy(&request,data,sizeof(request));
            // A zero length extends to end of media. Fence the entire disk
            // for both range and barrier requests, including legacy flushes.
            if ((request.options & ~DK_SYNCHRONIZE_OPTION_BARRIER) ||
                request.offset>disk_bytes[i] || request.length>disk_bytes[i]-request.offset)
                return EINVAL;
            for (unsigned j=0;j<sizeof(request.reserved0160);++j)
                if (request.reserved0160[j]) return EINVAL;
        }
        lck_mtx_lock(&nx_disk_lock);
        int ok=disk_available() && nx769j_owner_synchronize();
        lck_mtx_unlock(&nx_disk_lock);
        return ok ? 0 : EIO;
    }
    case DKIOCUNMAP: case DKIOCFORMAT:return EROFS;
    default:return ENOTTY;
    }
}
static void disk_strategy(buf_t bp) {
    unsigned i=minor(buf_device(bp));
    uint32_t length=buf_count(bp);
    uint32_t resid=length;
    int err=0;
    int write=!(buf_flags(bp)&B_READ);
    if (!disk_valid(i) || buf_blkno(bp)<0) err=EINVAL;
    else if (write && !disk_writable(i)) err=EROFS;
    else {
        uint32_t size=__atomic_load_n(&logical[i],__ATOMIC_ACQUIRE);
        uint64_t block=(uint64_t)buf_blkno(bp);
        if (block>disk_bytes[i]/size || length>disk_bytes[i]-block*size) err=EINVAL;
        else if (length) {
            caddr_t address=NULL;
            err=buf_map(bp,&address);
            if (!err) {
                if (!address) err=EIO;
                else if (i==2) {
                    lck_mtx_lock(&nx_disk_lock);
                    if (disk_available())
                        resid-=(uint32_t)nx769j_owner_transfer_bytes(block*size,length,address,write);
                    if (resid) err=EIO;
                    lck_mtx_unlock(&nx_disk_lock);
                } else if (!nx769j_verified_read(i,block*size,length,(uint8_t *)address)) err=EIO;
                else resid=0;
                int unmap_error=buf_unmap(bp);
                if (!err) err=unmap_error;
            }
        }
    }
    if (err) buf_seterror(bp,err);
    buf_setresid(bp,resid);
    buf_biodone(bp);
}
static const struct bdevsw disk_ops={
    .d_open=disk_open,.d_close=disk_close,.d_strategy=disk_strategy,.d_ioctl=disk_ioctl,
    .d_dump=eno_dump,.d_psize=disk_size,.d_type=D_DISK
};
int nx769j_publish_disks(const uint64_t *sizes) {
    if (disk_major>=0 || !sizes || !sizes[0] || !sizes[1]) return 0;
    disk_bytes[0]=sizes[0];disk_bytes[1]=sizes[1];
    lck_mtx_lock(&nx_disk_lock);
    if (!disk_available()) {
        lck_mtx_unlock(&nx_disk_lock);
        return 0;
    }
    owner_mode=nx769j_owner_prepare();
    uint64_t hfs_blocks=owner_mode==3 ? nx769j_owner_hfs_blocks() : 0;
    if (owner_mode==3 && hfs_blocks!=NX_HFS_ORIGINAL_BLOCKS && hfs_blocks!=NX_HFS_GROWN_BLOCKS)
        owner_mode=-1;
    if (owner_mode<0) {
        printf("NX769J OwnerData admission failed; root disks remain read-only\n");
        owner_mode=0;
    }
    lck_mtx_unlock(&nx_disk_lock);
    disk_bytes[2]=owner_mode==3 ? hfs_blocks*4096ULL : 4ULL<<30;
    disk_major=bdevsw_add(-1,&disk_ops);
    if (disk_major<0) return 0;
    void *os=devfs_make_node(nx769j_resident_device(0),DEVFS_BLOCK,UID_ROOT,GID_WHEEL,0400,"nxos");
    void *system=os ? devfs_make_node(nx769j_resident_device(1),DEVFS_BLOCK,UID_ROOT,GID_WHEEL,0400,"nxsystem") : NULL;
    if (!system || (owner_mode && !devfs_make_node(nx769j_resident_device(2),DEVFS_BLOCK,
            UID_ROOT,GID_WHEEL,disk_writable(2)?0600:0400,owner_mode==3?"nxvar":"nxdata"))) {
        if (system) devfs_remove(system);
        if (os) devfs_remove(os);
        bdevsw_remove(disk_major,&disk_ops);disk_major=-1;
        return 0;
    }
    if (owner_mode==3) printf("NX769J /dev/nxvar blocks=%llu writable=1\n",(unsigned long long)hfs_blocks);
    else if (owner_mode) printf("NX769J /dev/nxdata blocks=1048576 writable=%d\n",disk_writable(2));
    printf("NX769J XNU verified /dev/nxos and /dev/nxsystem major=%d\n",disk_major);
    return 1;
}
