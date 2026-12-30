// SPDX-License-Identifier: BSD-2-Clause-Patent
// A single offline-identified LaunchServices store in a volatile overlay.
#if !defined(NX769J_HFS_LS_REBUILD) || NX769J_HFS_LS_REBUILD != 1 || \
    !defined(NX769J_HFS_SHADOW) || NX769J_HFS_SHADOW != 1 || \
    defined(NX769J_HFS_LS_ARCHIVE) || defined(NX769J_HFS_SESSION_TRIAL) || defined(NX769J_HFS_PERSONA_ARCHIVE)
#error "LaunchServices recovery requires a dedicated shadow build"
#endif
#include "Nx769jLsStore.inc"

static int
nx769j_ls_shadow_rebuild(proc_t p, user_addr_t scratch, vnode_t root)
{
    if (!nx769j_hfs_shadow_active()) return EROFS;
    vnode_t target = NULLVP, file = NULLVP, archive = NULLVP;
    int error = nx769j_ls_find_original(root, &target, &file);
    if (!error && !nx769j_hfs_shadow_active()) error = EROFS;
    if (!error) error = nx769j_ls_move(p, scratch, target, nx_ls_store, NULL);
    if (!error) error = nx769j_ram_child(target, nx_ls_saved, false, &archive);
    if (!error && archive != file) error = ESTALE;
    if (archive) vnode_put(archive);
    if (file) vnode_put(file);
    if (target) vnode_put(target);
    return error;
}
