// SPDX-License-Identifier: BSD-2-Clause-Patent
// Before launchd, preserve the two R291b stores under exclusive names in
// the volatile HFSX overlay. LaunchServices owns all subsequent creation.
#if !defined(NX769J_WIDGET_LS_SHADOW) || NX769J_WIDGET_LS_SHADOW != 1 || \
    !defined(NX769J_D94_RUNTIME) || NX769J_D94_RUNTIME != 1 || \
    !defined(NX769J_RESIDENT_IO) || NX769J_RESIDENT_IO != 1 || \
    !defined(NX769J_HFS_PREBOOT) || NX769J_HFS_PREBOOT != 1 || \
    !defined(NX769J_HFS_SHADOW) || NX769J_HFS_SHADOW != 1 || \
    !defined(NX769J_HFS_BV4) || NX769J_HFS_BV4 != 1 || \
    !defined(NX769J_APFS_APP_ALIAS) || NX769J_APFS_APP_ALIAS != 1 || \
    !defined(NX769J_APP_DIRECTORY) || NX769J_APP_DIRECTORY != 1 || \
    defined(NX769J_WIDGET_LS_PERSIST) || defined(NX769J_HFS_16G) || \
    defined(NX769J_HFS_SESSION_TRIAL) || defined(NX_HFS_HOST_GEOMETRY) || \
    (defined(NX769J_HFS_SHADOW_GROW) && NX769J_HFS_SHADOW_GROW != 1) || \
    defined(NX769J_HFS_EXPLICIT_D) || defined(NX769J_HFS_LS_ARCHIVE) || \
    defined(NX769J_HFS_LS_REBUILD) || defined(NX769J_HFS_PERSONA_ARCHIVE) || \
    defined(NX769J_LS_R281_SLOT) || defined(NX769J_HFS_BV4_PROBE) || defined(NX769J_CALENDAR_CACHE)
#error "Widget registration requires the dedicated original HFSX shadow build"
#endif

#include "Nx769jUfsShutdown.h"
extern int nx769j_hfs_shadow_active(void);
extern int32_t nx769j_hfs_shadow_budget(void);
extern dev_t nx769j_resident_device(unsigned);
#if defined(NX769J_HFS_SHADOW_GROW)
#include "Nx769jHfsWindow.h"
#if NX_HFS_BLOCKS != 786432ULL || NX_HFS_MEDIA_BLOCKS != 4194304ULL
#error "Widget shadow growth requires the original 3 GiB backing and 16 GiB volatile view"
#endif
extern int nx769j_hfs_shadow_grow_ready(void);
extern uint64_t nx769j_owner_hfs_blocks(void);
#endif

static int
nx_widget_mount(vnode_t root, mount_t mp)
{
    if (!root || !mp || vnode_mount(root) != mp || !vnode_isvroot(root) ||
        !vnode_isdir(root) || vnode_mountedhere(root) || vfs_isrdonly(mp) ||
        (vfs_flags(mp) & (MNT_JOURNALED | MNT_NOATIME)) != (MNT_JOURNALED | MNT_NOATIME))
        return EROFS;
    const struct vfsstatfs *fs = vfs_statfs(mp);
    if (!fs || strcmp(fs->f_fstypename, "hfs") || fs->f_bsize != 4096) return EXDEV;
#if defined(NX769J_HFS_SHADOW_GROW)
    // The mount path validated the original seed before hfs_extendfs.
    // Require the completed volume and its live shadow transport on each
    // check. Both pinned files must still map inside the original 3 GiB.
    if (fs->f_blocks != NX_HFS_MEDIA_BLOCKS ||
        nx769j_owner_hfs_blocks() != NX_HFS_MEDIA_BLOCKS) return EXDEV;
    if (!nx769j_hfs_shadow_grow_ready()) return EROFS;
#else
    if (fs->f_blocks != 786432) return EXDEV;
#endif
    dev_t expected = nx769j_resident_device(2);
    vnode_t dev = vfs_devvp(mp);
    if (!dev) return ENXIO;
    bool exact = expected != NODEV && vnode_isblk(dev) && vnode_specrdev(dev) == expected;
    vnode_put(dev);
    if (!exact) return EXDEV;
    // Only the shadow transport exports both predicates. Check the live
    // driver and reject any physical, draining, failed or mixed session.
    const uint32_t state = nx769j_ufs_shutdown_state();
    if ((state & ~(NX_UFS_WRITE_SEEN | NX_UFS_SYNC_OK)) !=
        (NX_UFS_ADMITTED | NX_UFS_HFSX | NX_UFS_SHADOW) ||
        nx769j_hfs_shadow_budget() <= 0 || !nx769j_hfs_shadow_active()) return EROFS;
    return 0;
}

#include "Nx769jWidgetLsCommon.inc"

// Data fork extents are relative to the 3 GiB HFSX mount in 4 KiB blocks.
static const struct nx_widget_store nx_widget_stores[2] = {
    {"com.apple.LaunchServices-33554481-v2.csstore", ".nx769j-widget-main",
     53739, 11726848, {{367733,2863},{0,0}},
     {0xcd,0xe1,0xbd,0xe4,0x78,0xf1,0xfa,0x44,0x45,0xd1,0x2f,0x96,0xe4,0xe4,0x95,0x29,
      0x11,0x65,0x4c,0xc3,0x21,0x5f,0x25,0x11,0x5d,0xa9,0xbe,0x70,0x80,0x11,0xc5,0xfc}},
    {"SystemDataOnly-com.apple.LaunchServices-33554481-v2.csstore", ".nx769j-widget-system",
     43754, 11152876, {{682626,1537},{684925,1186}},
     {0x22,0x43,0x91,0x2e,0x92,0xa7,0xc0,0x8b,0xb0,0x8b,0xd4,0x9b,0xc7,0xcb,0x13,0x47,
      0x0b,0x0c,0xab,0xab,0x1d,0xdd,0x4c,0x7e,0x34,0x81,0x25,0xc2,0xe6,0x63,0xdd,0xec}},
};

// On success both moves are confirmed. On error, zero means no rename
// was attempted or both originals were fully verified after rollback.
// Any nonzero count on error requires abandoning this overlay before boot.
static int __attribute__((noinline))
nx769j_widget_ls_shadow(proc_t p, user_addr_t scratch, vnode_t root, mount_t mp, unsigned *moved)
{
    if (!moved) return EINVAL;
    *moved = 0;
    if (!p || p != vfs_context_proc(vfs_context_current()) || proc_pid(p) != 1 ||
        !scratch || scratch > UINT64_MAX - 4096) return EINVAL;
    int error = nx_widget_mount(root, mp);
    vnode_t dir = NULLVP, files[2] = {};
    if (!error) error = nx_widget_cache(root, mp, &dir);
    uint8_t *buf = NULL;
    if (!error && !(buf = kalloc_data(16384, Z_WAITOK))) error = ENOMEM;

    // Validate both originals and both empty destinations before any rename.
    for (unsigned i = 0; !error && i < 2; ++i) {
        const struct nx_widget_store *file = &nx_widget_stores[i];
        error = nx769j_ram_child(dir, file->name, false, &files[i]);
        if (!error) error = nx_widget_expect(dir, file->saved, NULLVP);
        if (!error) error = nx_widget_check(files[i], mp, file, buf);
    }
    for (unsigned i = 0; !error && i < 2; ++i)
        error = nx_widget_move(p, scratch, root, mp, dir, files[i], &nx_widget_stores[i], false, moved);
    if (!error) error = nx_widget_pair(root, mp, dir, files, buf, nx_widget_stores, 2);
    if (error && *moved) {
        int rollback = 0;
        for (unsigned i = *moved; i-- > 0;) {
            const struct nx_widget_store *file = &nx_widget_stores[i];
            if (!nx_widget_expect(dir, file->name, files[i]) &&
                !nx_widget_expect(dir, file->saved, NULLVP)) continue;
            int revert = nx_widget_move(p, scratch, root, mp, dir, files[i], file, true, moved);
            if (revert && !rollback) rollback = revert;
        }
        if (!rollback) rollback = nx_widget_pair(root, mp, dir, files, buf, nx_widget_stores, 0);
        if (!rollback) {
            *moved = 0;
        } else {
            printf("NX769J WIDGET LS rollback error=%d cause=%d\n", rollback, error);
            error = rollback;
        }
    }
    if (buf) kfree_data(buf, 16384);
    if (files[1]) vnode_put(files[1]);
    if (files[0]) vnode_put(files[0]);
    if (dir) vnode_put(dir);
    return error;
}
