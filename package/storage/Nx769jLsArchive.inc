// SPDX-License-Identifier: BSD-2-Clause-Patent
// One-time migration, omitted from the normal persistent kernel.
#if !defined(NX769J_HFS_LS_ARCHIVE) || NX769J_HFS_LS_ARCHIVE != 1 || \
    !defined(NX769J_HFS_PREBOOT) || NX769J_HFS_PREBOOT != 1 || \
    defined(NX769J_HFS_SHADOW) || defined(NX769J_HFS_LS_REBUILD) || \
    defined(NX769J_HFS_SESSION_TRIAL) || defined(NX769J_HFS_PERSONA_ARCHIVE)
#error "The physical LaunchServices archive requires a dedicated image"
#endif
#include "Nx769jLsStore.inc"

static int
nx769j_ls_expect(vnode_t dir, const char *name, vnode_t expected)
{
    vnode_t actual = NULLVP;
    int error = nx769j_ram_child(dir, name, false, &actual);
    if (error == ENOENT && !expected) return 0;
    if (error) return error;
    if (!expected) error = EEXIST;
    else if (actual != expected) error = ESTALE;
    vnode_put(actual);
    return error;
}

#ifdef NX769J_LS_R281_SLOT
__attribute__((noinline))
#endif
static int
nx769j_ls_archive(proc_t p, user_addr_t scratch, vnode_t root)
{
    // The caller checked the HFSX identity and the read-only application
    // view before launchd. A mismatched private recovery input must fail.
#ifdef NX769J_LS_R281_SLOT
    if (nx_ls_original_id != 39172 || nx_ls_original_size != 10080256) return ESTALE;
#endif
    if (!nx769j_hfs_physical_active() || !vnode_isvroot(root) || vnode_mountedhere(root) ||
        vfs_isrdonly(vnode_mount(root)) || !(vfs_flags(vnode_mount(root)) & MNT_JOURNALED) ||
        strcmp(vfs_statfs(vnode_mount(root))->f_fstypename, "hfs")) return EROFS;
    vnode_t dir = NULLVP, file = NULLVP;
    int error = nx769j_ls_find_original(root, &dir, &file);
    if (error) return error;
    vfs_context_t ctx = vfs_context_current();
    error = nx769j_ls_expect(dir, nx_ls_saved, NULLVP);
    if (!error) error = VNOP_IOCTL(file, F_FULLFSYNC, NULL, 0, ctx);
    if (!error) error = nx769j_ls_expect(dir, nx_ls_store, file);
    if (!error) error = nx769j_ls_expect(dir, nx_ls_saved, NULLVP);
    if (!error && !nx769j_hfs_physical_active()) error = EROFS;
    if (!error) {
        int closed = 0;
        error = nx769j_move_exclusive(p, scratch, dir, nx_ls_store, &closed);
        if (!error) {
            // A close error cannot undo a rename. Flush the directory and
            // verify the result even when a previous step already failed.
            int flush = VNOP_IOCTL(dir, F_FULLFSYNC, NULL, 0, ctx);
            int check = nx769j_ls_expect(dir, nx_ls_saved, file);
            if (!check) check = nx769j_ls_expect(dir, nx_ls_store, NULLVP);
            if (!check) check = nx769j_ls_check_original(file);
            if (!check && !nx769j_hfs_physical_active()) check = EIO;
            error = closed ? closed : (flush ? flush : check);
        }
    }
    vnode_put(file);
    vnode_put(dir);
    return error;
}
