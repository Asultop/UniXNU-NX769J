// SPDX-License-Identifier: BSD-2-Clause-Patent
// Only an existing HFSX skeleton is eligible. A fresh seed still follows
// the exclusive mkdir path. No directory is added, renamed or removed here.
static int
nx769j_hfs_preboot_tree(vnode_t data_root)
{
    static const char *const names[] = {"ngpu", "preboot", "Cryptexes", "OS", "System", "usr"};
    static const unsigned parents[] = {0, 1, 2, 3, 4, 4};
    static const unsigned children[] = {0, 1, 1, 2, 0, 0};
    vnode_t dirs[7] = {data_root};
    mount_t mp = vnode_mount(data_root);
    vfs_context_t ctx = vfs_context_current();
    int error = 0;
    if (!mp || !vnode_isvroot(data_root) || vnode_mountedhere(data_root) ||
        vfs_isrdonly(mp) || !(vfs_flags(mp) & MNT_JOURNALED) ||
        strcmp(vfs_statfs(mp)->f_fstypename, "hfs")) return EXDEV;

    for (unsigned i = 0; !error && i < sizeof(names) / sizeof(names[0]); ++i) {
        error = nx769j_ram_child(dirs[parents[i]], names[i], true, &dirs[i + 1]);
        if (error) break;
        for (unsigned j = 0; j <= i; ++j) {
            if (dirs[j] == dirs[i + 1]) error = ELOOP;
        }
        if (error) break;
        struct vnode_attr va;
        VATTR_INIT(&va);
        VATTR_WANTED(&va, va_uid);
        VATTR_WANTED(&va, va_gid);
        VATTR_WANTED(&va, va_mode);
        VATTR_WANTED(&va, va_flags);
        VATTR_WANTED(&va, va_acl);
        VATTR_WANTED(&va, va_dirlinkcount);
        VATTR_WANTED(&va, va_nchildren);
        error = vnode_getattr(dirs[i + 1], &va, ctx);
        bool no_acl = VATTR_IS(&va, va_acl, NULL);
        if (VATTR_IS_NOT(&va, va_acl, NULL)) kauth_acl_free(va.va_acl);
        if (error) break;
        if (!no_acl || !VATTR_IS(&va, va_uid, 0) || !VATTR_IS(&va, va_gid, 0) ||
            !VATTR_IS(&va, va_flags, 0) || !VATTR_IS(&va, va_dirlinkcount, 1) ||
            !VATTR_IS_SUPPORTED(&va, va_mode) || (va.va_mode & 07777) != 0755) {
            error = EACCES;
        } else if (i && !VATTR_IS(&va, va_nchildren, children[i])) {
            error = EINVAL;
        }
    }
    if (!error) {
        vnode_t source = NULLVP;
        error = vnode_lookup("/private/var/ngpu/preboot", VNODE_LOOKUP_NOFOLLOW_ANY, &source, ctx);
        if (!error) {
            if (source != dirs[2]) error = EXDEV;
            vnode_put(source);
        }
    }
    for (unsigned i = 1; i < sizeof(dirs) / sizeof(dirs[0]); ++i) {
        if (dirs[i]) vnode_put(dirs[i]);
    }
    return error;
}
