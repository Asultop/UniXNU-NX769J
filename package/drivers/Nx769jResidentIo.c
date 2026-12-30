// SPDX-License-Identifier: BSD-2-Clause-Patent
// The XNU controller owner serializes verified reads, Data I/O and shutdown.
#include <sys/types.h>
#include <sys/vnode.h>
#include <kern/locks.h>
#include <kern/clock.h>
#include <miscfs/devfs/devfs.h>
#include <sys/conf.h>
#include <sys/errno.h>
#include <sys/proc.h>
#include <sys/systm.h>
#include <sys/uio.h>
#include <mach/mach_time.h>
#include "Nx769jResident.h"

struct nx_resident_page nx769j_resident_page __attribute__((aligned(4096))) = {
    .magic=NX_SERVICE_MAGIC, .version=1, .size=sizeof(struct nx_resident_page)
};
static LCK_GRP_DECLARE(nx_io_group,"nx769j-resident");
static LCK_MTX_DECLARE(nx_touch_lock,&nx_io_group);
static LCK_MTX_DECLARE(nx_disk_lock,&nx_io_group);
struct touch_sample { uint8_t bytes[62]; };
static struct touch_sample samples[512];
static unsigned producer,consumer,opened,ready,stopped;
static uint64_t last_touch;
static int touch_open(dev_t d,int flags,int type,struct proc *p) {
    if (flags & FWRITE) return EROFS;
    return __atomic_exchange_n(&opened,1,__ATOMIC_ACQ_REL) ? EBUSY : 0;
}
static int touch_close(dev_t d,int flags,int type,struct proc *p) {
    __atomic_store_n(&opened,0,__ATOMIC_RELEASE);
    return 0;
}
static int touch_read(dev_t d,struct uio *uio,int flags) {
    struct touch_sample sample;
    if (uio_resid(uio)<(user_ssize_t)sizeof(sample)) return EINVAL;
    lck_mtx_lock(&nx_touch_lock);
    while (consumer==producer && !stopped) {
        int error=(flags & IO_NDELAY) ? EWOULDBLOCK :
            msleep(samples,&nx_touch_lock,PZERO|PCATCH,"nx769j-touch",NULL);
        if (error) { lck_mtx_unlock(&nx_touch_lock); return error; }
    }
    if (stopped) { lck_mtx_unlock(&nx_touch_lock); return ENXIO; }
    sample=samples[consumer++ & 511];
    lck_mtx_unlock(&nx_touch_lock);
    return uiomove((caddr_t)&sample,sizeof(sample),uio);
}
static struct cdevsw touch_ops={
    .d_open=touch_open,.d_close=touch_close,.d_read=touch_read,.d_write=eno_rdwrt,
    .d_ioctl=eno_ioctl,.d_stop=eno_stop,.d_reset=eno_reset,.d_select=eno_select,
    .d_mmap=eno_mmap,.d_strategy=eno_strat
};
int nx769j_resident_input_start(void) {
    int major=cdevsw_add(-1,&touch_ops);
    if (major<0) return 0;
    if (!devfs_make_node(makedev(major,0),DEVFS_CHAR,UID_ROOT,GID_WHEEL,0600,"nx769j-touch")) {
        cdevsw_remove(major,&touch_ops);
        return 0;
    }
    __atomic_store_n(&ready,1,__ATOMIC_RELEASE);
    return 1;
}
#ifndef NX769J_RESIDENT_HID
int nx769j_hid_touch(const uint8_t *report,unsigned bytes) {
    if (!report || bytes!=62 || report[0]!=3 || !report[61] || report[61]>10 ||
        !__atomic_load_n(&ready,__ATOMIC_ACQUIRE)) return 0;
    lck_mtx_lock(&nx_touch_lock);
    if (stopped) { lck_mtx_unlock(&nx_touch_lock);return 0; }
    // A newly opened reader starts with current contacts, not stale boot input.
    if (!__atomic_load_n(&opened,__ATOMIC_ACQUIRE)) consumer=producer;
    if (producer-consumer>=512) { lck_mtx_unlock(&nx_touch_lock);return 0; }
    memcpy(samples[producer++ & 511].bytes,report,62);
    lck_mtx_unlock(&nx_touch_lock);
    wakeup(samples);
    return 1;
}
#endif
void nx769j_opp_touch(uint64_t now) { __atomic_store_n(&last_touch,now,__ATOMIC_RELEASE); }
uint64_t nx769j_resident_last_touch(void) { return __atomic_load_n(&last_touch,__ATOMIC_ACQUIRE); }
uint32_t nx769j_gop_copy_number(void) {
    return __atomic_load_n(&nx769j_resident_page.paints,__ATOMIC_ACQUIRE);
}
int nx769j_resident_claim_panel(void);
int nx769j_resident_claim_panel(void) {
    struct nx_resident_page *page=&nx769j_resident_page;
    if (__atomic_load_n(&page->display_ack,__ATOMIC_ACQUIRE)) return 1;
    __atomic_store_n(&page->display_request,1,__ATOMIC_RELEASE);
    return 0; // Retry the held frame at the next tick after CPU0 finishes.
}

#include "Nx769jResidentDisk.inc"

extern int nx769j_resident_ufs_read(uint64_t,unsigned,void *);
#if defined(NX769J_UFS_ROOT_PAIR) && NX769J_UFS_ROOT_PAIR
extern int nx769j_resident_ufs_read_pair(uint64_t,void *,void *);
int nx769j_resident_read_pair(uint64_t,void *,void *);
int nx769j_resident_read_pair(uint64_t block,void *first,void *second) {
    if (!first || !second || first==second || block>NX_UNIXNU_BLOCKS-2*NX_READ_BLOCKS) return EINVAL;
    lck_mtx_lock(&nx_disk_lock);
    const int result=disk_available() ? nx769j_resident_ufs_read_pair(block,first,second) : EIO;
    lck_mtx_unlock(&nx_disk_lock);
    return result;
}
#endif
int nx769j_resident_read(uint64_t block,unsigned count,void *dst) {
    if (!dst || !count || count>NX_READ_BLOCKS || block>NX_UNIXNU_BLOCKS-count) return EINVAL;
    lck_mtx_lock(&nx_disk_lock);
    int result=EIO;
    if (disk_available() && nx769j_resident_ufs_read(block,count,dst)) result=0;
    lck_mtx_unlock(&nx_disk_lock);
    return result;
}
void nx769j_resident_stop(void) {
    lck_mtx_lock(&nx_touch_lock);stopped=1;lck_mtx_unlock(&nx_touch_lock);
    wakeup(samples);
    lck_mtx_lock(&nx_disk_lock);
    __atomic_store_n(&nx769j_resident_page.stop,1,__ATOMIC_RELEASE);
    __asm__ volatile("dsb sy\nsev" ::: "memory");
    lck_mtx_unlock(&nx_disk_lock);
}
