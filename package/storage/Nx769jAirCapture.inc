// SPDX-License-Identifier: MIT
// One supervised boot with the 24A446 R272 compositor. The normal kernel
// does not compile this file. No file lookup or directory walk at shutdown.
#if NX769J_AIR_CAPTURE != 1 || !NX769J_RESIDENT_IO || !DEVELOPMENT || XNU_TARGET_OS_OSX || \
    NX769J_ROOT_IDENTITY != 1 || defined(NX769J_HFS_16G)
#error "AIR capture requires a 24A446 development shadow"
#endif
#include <libkern/crypto/sha2.h>
#include <pexpert/pexpert.h>
#include "Nx769jAirRecord.h"
#include "Nx769jUfsShutdown.h"

extern dev_t nx769j_resident_device(unsigned);
extern int32_t nx769j_hfs_shadow_budget(void);
static struct {
    unsigned offset, length;
} nx_air_slots[NX_AIR_FILES];
static uint8_t nx_air_pool[NX_AIR_BYTES];
static uint64_t nx_air_used;
static unsigned nx_air_counts[6];

static bool
nx_air_shadow(void)
{
    return (nx769j_ufs_shutdown_state() & ~(NX_UFS_WRITE_SEEN | NX_UFS_SYNC_OK)) ==
        (NX_UFS_ADMITTED | NX_UFS_HFSX | NX_UFS_SHADOW) && nx769j_hfs_shadow_budget() > 0;
}

// Each writer reserves its own bytes and publishes once. An interrupted
// writer has length zero and is skipped. No consumer can change the archive.
static int
nx_air_claim(unsigned n, unsigned *offset)
{
    uint64_t old = __atomic_load_n(&nx_air_used, __ATOMIC_RELAXED);
    for (;;) {
        unsigned i = (unsigned)(old >> 32), pos = (unsigned)old;
        if (i >= NX_AIR_FILES || pos > NX_AIR_BYTES || n > NX_AIR_BYTES - pos) return -1;
        uint64_t next = old + (1ULL << 32) + n;
        if (__atomic_compare_exchange_n(&nx_air_used, &old, next, false,
            __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {
            *offset = pos;
            return (int)i;
        }
    }
}

const uint8_t *nx769j_air_entry(unsigned, unsigned *);
const uint8_t *
nx769j_air_entry(unsigned i, unsigned *n)
{
    if (i >= NX_AIR_FILES || !nx_air_shadow()) return NULL;
    unsigned len = __atomic_load_n(&nx_air_slots[i].length, __ATOMIC_ACQUIRE);
    if (!len || len > NX_AIR_MAX || nx_air_slots[i].offset > NX_AIR_BYTES - len) return NULL;
    *n = len;
    return nx_air_pool + nx_air_slots[i].offset;
}

static void
nx_air_count(unsigned i)
{
    __atomic_fetch_add(&nx_air_counts[i], 1, __ATOMIC_RELAXED);
}

void nx769j_air_stats(unsigned [6]);
void
nx769j_air_stats(unsigned counts[6])
{
    for (unsigned i = 0; i < 6; ++i)
        counts[i] = __atomic_load_n(&nx_air_counts[i], __ATOMIC_RELAXED);
}

static void
nx_air_created(vfs_context_t ctx, vnode_t file, vnode_t parent,
    const struct componentname *src, const struct componentname *dst)
{
    if (dst->cn_namelen != 70 || memcmp(dst->cn_nameptr + 64, ".nmir3", 6)) return;
    static const uint8_t compositor[16] =
        {0xbf,0xd0,0x4c,0xd7,0xa5,0xf5,0x31,0x4c,0x94,0x70,0x34,0x94,0xb9,0x17,0x7e,0x03};
    proc_t p = vfs_context_proc(ctx);
    int enabled = 0;
    if (!p || p != current_proc() || strcmp(p->p_name, "backboardd") ||
        !PE_parse_boot_argn("nx-air", &enabled, sizeof(enabled)) || enabled != 1) return;
    nx_air_count(0);
    uint8_t uuid[16] = {0};
    proc_getexecutableuuid(p, uuid, sizeof(uuid));
    if (memcmp(uuid, compositor, sizeof(uuid)) || kauth_cred_getuid(vfs_context_ucred(ctx)) != 501 ||
        !file || !parent || !vnode_isreg(file) || vnode_isnamedstream(file) || !vnode_isdir(parent) ||
        !nx_air_shadow()) return;
    nx_air_count(1);
    mount_t mp = vnode_mount(parent);
    if (!mp || mp != vnode_mount(file) || vfs_isrdonly(mp) ||
        !(vfs_flags(mp) & MNT_NOATIME)) return;
    const struct vfsstatfs *fs = vfs_statfs(mp);
    if (!fs || strcmp(fs->f_fstypename, "hfs") || fs->f_bsize != 4096 ||
        fs->f_blocks != 4194304) return;
    dev_t device = nx769j_resident_device(2);
    vnode_t dev = vfs_devvp(mp);
    if (!dev) return;
    bool exact = device != NODEV && vnode_isblk(dev) && vnode_specrdev(dev) == device;
    vnode_put(dev);
    if (!exact) return;
    nx_air_count(2);
    char path[160] = {0};
    int len = sizeof(path);
    uint8_t key[32];
    if (vn_getpath(parent, path, &len) || !nx_air_name(src->cn_nameptr, src->cn_namelen,
        dst->cn_nameptr, dst->cn_namelen, path, (unsigned)proc_getpid(p), key)) return;
    nx_air_count(3);
    struct vnode_attr va;
    VATTR_INIT(&va);
    VATTR_WANTED(&va, va_uid);
    VATTR_WANTED(&va, va_gid);
    VATTR_WANTED(&va, va_mode);
    VATTR_WANTED(&va, va_data_size);
    VATTR_WANTED(&va, va_fileid);
    VATTR_WANTED(&va, va_linkid);
    VATTR_WANTED(&va, va_nlink);
    if (vnode_authorize(file, NULLVP, KAUTH_VNODE_READ_DATA, ctx) ||
        vnode_getattr(file, &va, ctx) || !VATTR_IS(&va, va_uid, 501) || !VATTR_IS(&va, va_gid, 501) ||
        !VATTR_IS_SUPPORTED(&va, va_mode) || (va.va_mode & 07777) != 0644 ||
        !VATTR_IS_SUPPORTED(&va, va_fileid) || !VATTR_IS(&va, va_linkid, va.va_fileid) ||
        !VATTR_IS(&va, va_nlink, 1) || !VATTR_IS_SUPPORTED(&va, va_data_size) ||
        va.va_data_size <= NX_AIR_BINARY || va.va_data_size > NX_AIR_MAX) return;
    nx_air_count(4);
    unsigned n = (unsigned)va.va_data_size, offset;
    int slot = nx_air_claim(n, &offset);
    if (slot < 0) return;
    uint8_t *data = nx_air_pool + offset;
    int resid = 0;
    if (vn_rdwr(UIO_READ, file, (caddr_t)data, (int)n, 0, UIO_SYSSPACE, 0,
        vfs_context_ucred(ctx), &resid, p) || resid || !nx_air_record(data, n, key) || !nx_air_shadow()) {
        bzero(data, n);
        return;
    }
    nx_air_slots[slot].offset = offset;
    __atomic_store_n(&nx_air_slots[slot].length, n, __ATOMIC_RELEASE);
    nx_air_count(5);
}
