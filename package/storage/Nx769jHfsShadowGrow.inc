// SPDX-License-Identifier: BSD-2-Clause-Patent
// Called once after HFS has replayed its journal and the board has checked
// the mounted seed. The device must never grant a physical write.
#if !defined(NX769J_HFS_SHADOW_GROW) || NX769J_HFS_SHADOW_GROW != 1 || \
    !defined(NX769J_HFS_BV4) || NX769J_HFS_BV4 != 1
#error "Native shadow growth needs the shadow reader"
#endif
#include "Nx769jHfsWindow.h"

struct hfsmount;
extern int hfs_extendfs(struct hfsmount *, uint64_t, vfs_context_t);
extern int nx769j_hfs_shadow_grow_ready(void);
extern int32_t nx769j_hfs_shadow_budget(void);
extern uint64_t nx769j_owner_hfs_blocks(void);

static int
nx769j_hfs_grow_shadow(mount_t mp)
{
    struct hfsmount *hfsmp = vfs_fsprivate(mp);
    vfs_context_t ctx = vfs_context_current();
    const struct vfsstatfs *fs = vfs_statfs(mp);
    if (!hfsmp || !ctx || !fs || strcmp(fs->f_fstypename, "hfs") ||
        !nx769j_desktop_arg("nx-hfs-grow", 1) ||
        (vfs_flags(mp) & (MNT_RDONLY | MNT_JOURNALED)) != MNT_JOURNALED ||
        fs->f_bsize != 4096 || fs->f_blocks != NX_HFS_ORIGINAL_BLOCKS ||
        !nx769j_hfs_shadow_grow_ready() || nx769j_owner_hfs_blocks() != NX_HFS_MEDIA_BLOCKS)
        return EINVAL;
    // No transport lock across native HFS transactions. The pre-mount
    // capacity check deliberately precedes any filesystem mutation.
    int error = hfs_extendfs(hfsmp, NX_HFS_MEDIA_BLOCKS * 4096ULL, ctx);
    if (!error) error = vfs_update_vfsstat(mp, ctx, VFS_KERNEL_EVENT);
    fs = vfs_statfs(mp);
    if (!error && (!fs || fs->f_bsize != 4096 || fs->f_blocks != NX_HFS_MEDIA_BLOCKS ||
        fs->f_bfree > fs->f_blocks || !fs->f_bavail || fs->f_bavail > fs->f_bfree ||
        !nx769j_hfs_shadow_grow_ready() || fs->f_bavail > (uint32_t)nx769j_hfs_shadow_budget()))
        error = EIO;
    printf("NX769J HFSX shadow grow status=%d blocks=%llu free=%llu avail=%llu volatile=1\n",
        error, fs ? (unsigned long long)fs->f_blocks : 0ULL,
        fs ? (unsigned long long)fs->f_bfree : 0ULL, fs ? (unsigned long long)fs->f_bavail : 0ULL);
    return error;
}
