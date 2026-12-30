// SPDX-License-Identifier: BSD-2-Clause-Patent
// A separately selected 24A446 repair. Preserve the exact pre-launch LS
// pair under exclusive names. LaunchServices alone may create new stores.
#if !defined(NX769J_WIDGET_LS_PERSIST) || NX769J_WIDGET_LS_PERSIST != 1 || \
    !defined(NX769J_D94_RUNTIME) || NX769J_D94_RUNTIME != 1 || \
    !defined(NX769J_RESIDENT_IO) || NX769J_RESIDENT_IO != 1 || \
    !defined(NX769J_HFS_PREBOOT) || NX769J_HFS_PREBOOT != 1 || \
    !defined(NX769J_HFS_16G) || NX769J_HFS_16G != 1 || \
    !defined(NX769J_HFS_BV4) || NX769J_HFS_BV4 != 1 || \
    !defined(NX769J_APFS_APP_ALIAS) || NX769J_APFS_APP_ALIAS != 1 || \
    !defined(NX769J_APP_DIRECTORY) || NX769J_APP_DIRECTORY != 1 || \
    !defined(NX769J_ROOT_IDENTITY) || NX769J_ROOT_IDENTITY != 3 || \
    !defined(NX769J_ORDERLY_EDL) || NX769J_ORDERLY_EDL != 1 || \
    defined(NX769J_HFS_SHADOW) || defined(NX769J_HFS_SHADOW_GROW) || \
    defined(NX769J_HFS_SHADOW_PACK) || defined(NX769J_WIDGET_LS_SHADOW) || \
    defined(NX769J_WIDGET_REFRESH) || defined(NX769J_CALENDAR_CACHE) || \
    defined(NX769J_HFS_SESSION_TRIAL) || defined(NX_HFS_HOST_GEOMETRY) || \
    defined(NX769J_HFS_EXPLICIT_D) || defined(NX769J_HFS_LS_ARCHIVE) || \
    defined(NX769J_HFS_LS_REBUILD) || defined(NX769J_HFS_PERSONA_ARCHIVE) || \
    defined(NX769J_LS_R281_SLOT) || defined(NX769J_HFS_BV4_PROBE) || \
    defined(NX769J_AIR_CAPTURE) || defined(NX769J_AIR_SEED)
#error "Widget repair requires a dedicated physical 16 GiB HFSX build"
#endif

#include "Nx769jHfsWindow.h"
#include "Nx769jUfsShutdown.h"
#if NX_HFS_BLOCKS != 4194304ULL || NX_HFS_MEDIA_BLOCKS != NX_HFS_BLOCKS
#error "Unexpected physical widget volume geometry"
#endif
extern int nx769j_hfs_16g_active(void);
extern uint64_t nx769j_owner_hfs_blocks(void);
extern dev_t nx769j_resident_device(unsigned);

static int
nx_widget_mount(vnode_t root, mount_t mp)
{
    if (!root || !mp || vnode_mount(root) != mp || !vnode_isvroot(root) ||
        !vnode_isdir(root) || vnode_mountedhere(root) || vfs_isrdonly(mp) ||
        (vfs_flags(mp) & (MNT_JOURNALED | MNT_NOATIME)) != (MNT_JOURNALED | MNT_NOATIME))
        return EROFS;
    const struct vfsstatfs *fs = vfs_statfs(mp);
    if (!fs || strcmp(fs->f_fstypename, "hfs") || fs->f_bsize != 4096 ||
        fs->f_blocks != NX_HFS_BLOCKS || nx769j_owner_hfs_blocks() != NX_HFS_BLOCKS)
        return EXDEV;
    dev_t expected = nx769j_resident_device(2);
    vnode_t dev = vfs_devvp(mp);
    if (!dev) return ENXIO;
    bool exact = expected != NODEV && vnode_isblk(dev) && vnode_specrdev(dev) == expected;
    vnode_put(dev);
    if (!exact) return EXDEV;
    const uint32_t state = nx769j_ufs_shutdown_state();
    if ((state & ~(NX_UFS_WRITE_SEEN | NX_UFS_SYNC_OK)) !=
        (NX_UFS_ADMITTED | NX_UFS_HFSX | NX_UFS_PHYSICAL) || !nx769j_hfs_16g_active())
        return EROFS;
    return 0;
}

#include "Nx769jWidgetLsCommon.inc"

// The R346 restart backup confirmed both registrations were stale. The
// main file had changed identity since R295, the system file had not.
static const struct nx_widget_store nx_widget_stores[2] = {
    {"com.apple.LaunchServices-33554481-v2.csstore", ".nx769j-widget-main",
     59917, 11726848, {{399254,2863}},
     {0xdb,0x62,0x3b,0x62,0x95,0xc1,0xbe,0x4d,0x09,0xcf,0x38,0xfe,0xd0,0x32,0x76,0x13,
      0xe2,0xa3,0x03,0xfc,0x1e,0x42,0x53,0x50,0x04,0x87,0x2e,0x8b,0x81,0xb9,0xd2,0xd6}},
    {"SystemDataOnly-com.apple.LaunchServices-33554481-v2.csstore", ".nx769j-widget-system",
     43754, 11152876, {{682626,1537},{684925,1186}},
     {0x22,0x43,0x91,0x2e,0x92,0xa7,0xc0,0x8b,0xb0,0x8b,0xd4,0x9b,0xc7,0xcb,0x13,0x47,
      0x0b,0x0c,0xab,0xab,0x1d,0xdd,0x4c,0x7e,0x34,0x81,0x25,0xc2,0xe6,0x63,0xdd,0xec}},
};

#define NX_WIDGET_PERSIST_CALENDAR 1
#include "Nx769jCalendarCache.inc"
#undef NX_WIDGET_PERSIST_CALENDAR

struct nx_widget_repair {
    vnode_t cache, files[2];
    struct nx_cal_dir cal[2];
};

static int
nx_widget_full(vnode_t root, mount_t mp, vnode_t vp)
{
    int error = nx_widget_mount(root, mp);
    if (!error) error = VNOP_IOCTL(vp, F_FULLFSYNC, NULL, 0, vfs_context_current());
    return error ? error : nx_widget_mount(root, mp);
}

// A legal state has a prefix of preserved names, then a suffix of live
// originals. The order is main, system, timeline, snapshots. Once either
// replacement LS name exists, never inspect its contents or move it.
static int
nx_widget_open(vnode_t root, mount_t mp, struct nx_widget_repair *tx, unsigned *pending)
{
    int error = nx_widget_cache(root, mp, &tx->cache);
    if (error) return error;
    unsigned saved = 0;
    for (unsigned i = 0; i < 2; ++i) {
        const struct nx_widget_store *f = &nx_widget_stores[i];
        error = nx769j_ram_child(tx->cache, f->saved, false, &tx->files[i]);
        if (error == ENOENT) continue;
        if (error) return error;
        if (saved != i) return ESTALE;
        error = nx_widget_identity(tx->files[i], mp, f->id, 6732, f);
        if (error) return error;
        ++saved;
    }
    for (unsigned i = 0; i < saved; ++i) {
        error = nx_widget_expect(tx->cache, nx_widget_stores[i].name, NULLVP);
        if (error) return error == EEXIST && saved == 2 ? EALREADY : error;
    }
    *pending = saved;
    for (unsigned i = saved; i < 2; ++i) {
        error = nx769j_ram_child(tx->cache, nx_widget_stores[i].name, false, &tx->files[i]);
        if (error) return error;
    }
    for (unsigned i = 0; i < 2; ++i) {
        struct nx_cal_dir *c = &tx->cal[i];
        if (*pending == i + 2) {
            error = nx_cal_resolve(mp, i, &c->parent, &c->dir, true);
            if (!error) {
                ++*pending;
                continue;
            }
            if (error != ENOENT) return error;
            nx_cal_put(c);
            c->parent = c->dir = NULLVP;
        }
        error = nx_cal_resolve(mp, i, &c->parent, &c->dir, false);
        if (error) return error;
    }
    if (*pending == 4) {
        *pending = 0;
        return EALREADY;
    }
    return 0;
}

static int
nx_widget_verify(vnode_t root, mount_t mp, struct nx_widget_repair *tx,
    uint8_t *buf, unsigned saved)
{
    int error = nx_widget_pair(root, mp, tx->cache, tx->files, buf, nx_widget_stores, MIN(saved, 2u));
    for (unsigned i = 0; !error && i < 2; ++i)
        error = nx_cal_match(mp, i, &tx->cal[i], saved > i + 2);
    for (unsigned i = 0; !error && i < 3; ++i)
        error = nx_cal_check_file(mp, &nx_cal_pieces[i], buf);
    return error ? error : nx_widget_mount(root, mp);
}

// Flush the same parent after each attempt, including a late error on
// close. A failed rename may already have changed the visible namespace.
static int
nx_widget_preserve(proc_t p, user_addr_t scratch, vnode_t root, mount_t mp,
    struct nx_widget_repair *tx, unsigned i, bool reverse, unsigned *pending)
{
    vnode_t parent;
    int error;
    if (i < 2) {
        parent = tx->cache;
        error = nx_widget_move(p, scratch, root, mp, parent, tx->files[i],
            &nx_widget_stores[i], reverse, pending);
    } else {
        unsigned attempted = 0;
        parent = tx->cal[i - 2].parent;
        error = nx_cal_move(p, scratch, root, mp, i - 2, &tx->cal[i - 2], reverse, &attempted);
        if (attempted) *pending = 2 + attempted;
    }
    int flush = nx_widget_full(root, mp, parent);
    return error ? error : flush;
}

// Roll back only the verified prefix. If the last rename left its source
// intact, exclude it before checking the exact contents of all four names.
// Stop on a conflict and leave the nonzero count for the launchd gate.
static int __attribute__((noinline))
nx_widget_restore(proc_t p, user_addr_t scratch, vnode_t root, mount_t mp,
    struct nx_widget_repair *tx, uint8_t *buf, unsigned *pending)
{
    unsigned n = *pending;
    if (!n || n > 4) return EINVAL;
    unsigned last = n - 1;
    if (last < 2) {
        const struct nx_widget_store *f = &nx_widget_stores[last];
        if (!nx_widget_expect(tx->cache, f->name, tx->files[last]) &&
            !nx_widget_expect(tx->cache, f->saved, NULLVP)) --n;
    } else if (!nx_cal_match(mp, last - 2, &tx->cal[last - 2], false)) {
        --n;
    }
    int error = nx_widget_verify(root, mp, tx, buf, n);
    while (!error && n) {
        --n;
        error = nx_widget_preserve(p, scratch, root, mp, tx, n, true, pending);
        if (!error) error = nx_widget_verify(root, mp, tx, buf, n);
    }
    if (!error) *pending = 0;
    return error;
}

static int __attribute__((noinline))
nx769j_widget_ls_persist(proc_t p, user_addr_t scratch, vnode_t root, mount_t mp, unsigned *moved)
{
    if (!moved) return EINVAL;
    *moved = 0;
    if (!nx769j_desktop_arg("nx-widget-repair", 1)) return EACCES;
    if (!p || p != vfs_context_proc(vfs_context_current()) || proc_pid(p) != 1 ||
        !scratch || scratch > UINT64_MAX - 4096) return EINVAL;
    struct nx_widget_repair tx = {};
    unsigned pending = 0;
    uint8_t *buf = NULL;
    int error = nx_widget_mount(root, mp);
    if (!error) error = nx_widget_open(root, mp, &tx, &pending);
    if (!error && !(buf = kalloc_data(16384, Z_WAITOK))) error = ENOMEM;
    if (!error && pending) {
        // A previous boot stopped mid-transaction. Restore its exact
        // originals and leave any further repair to a separate boot.
        error = nx_widget_restore(p, scratch, root, mp, &tx, buf, &pending);
        if (!error) error = EAGAIN;
    } else if (!error) {
        struct timeval tv;
        microtime(&tv);
        // The last pinned Up Next entry expired at 2026-12-22 07:59:59 UTC.
        if (tv.tv_sec < 1797926400LL || tv.tv_sec >= 4102444800LL) error = EAGAIN;
        if (!error) error = nx_widget_verify(root, mp, &tx, buf, 0);
        for (unsigned i = 0; !error && i < 2; ++i) error = nx_widget_full(root, mp, tx.files[i]);
        if (!error) error = nx_widget_full(root, mp, tx.cache);
        for (unsigned i = 0; !error && i < 2; ++i) error = nx_widget_full(root, mp, tx.cal[i].parent);
        for (unsigned i = 0; !error && i < 4; ++i) {
            error = nx_widget_preserve(p, scratch, root, mp, &tx, i, false, &pending);
            if (!error) error = nx_widget_verify(root, mp, &tx, buf, i + 1);
        }
        if (error && pending) {
            int rollback = nx_widget_restore(p, scratch, root, mp, &tx, buf, &pending);
            if (rollback) error = rollback;
        }
    }
    if (buf) kfree_data(buf, 16384);
    for (unsigned i = 0; i < 2; ++i) {
        nx_cal_put(&tx.cal[i]);
        if (tx.files[i]) vnode_put(tx.files[i]);
    }
    if (tx.cache) vnode_put(tx.cache);
    *moved = MIN(pending, 2u);
    printf("NX769J WIDGET cache moved=%u status=%d\n", pending - *moved, error);
    return error;
}
