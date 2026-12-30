// SPDX-License-Identifier: BSD-2-Clause-Patent
// Resolve a single main store identified by an independently recovered volume.
#include "Nx769jLsRecovery.h"

static const char nx_ls_store[] = "com.apple.LaunchServices-33554481-v2.csstore";
#ifdef NX769J_LS_R281_SLOT
#if NX769J_LS_R281_SLOT != 1 || !defined(NX769J_APFS_APP_ALIAS) || NX769J_APFS_APP_ALIAS != 1
#error "R281 slot selection requires the same-volume alias view"
#endif
#if defined(NX769J_HFS_LS_ARCHIVE)
#if NX769J_HFS_LS_ARCHIVE != 1 || defined(NX769J_HFS_SHADOW) || defined(NX769J_HFS_LS_REBUILD) || \
    !defined(NX769J_APP_DIRECTORY) || NX769J_APP_DIRECTORY != 1 || \
    !defined(NX769J_COLD_SAFARI_INFO_ID) || NX769J_COLD_SAFARI_INFO_ID != 0x0fffffff000874fdULL
#error "R281 physical recovery requires the D94 application view"
#endif
#elif !defined(NX769J_HFS_SHADOW) || NX769J_HFS_SHADOW != 1 || \
    !defined(NX769J_HFS_LS_REBUILD) || NX769J_HFS_LS_REBUILD != 1
#error "R281 slot selection requires a dedicated alias build"
#endif
static const char nx_ls_saved[] = ".nx769j-r281-com.apple.LaunchServices-33554481-v2.csstore";
#else
#if defined(NX769J_APFS_APP_ALIAS) && NX769J_APFS_APP_ALIAS == 1 && defined(NX769J_HFS_LS_ARCHIVE)
#error "The original archive destination is unavailable for R281"
#endif
static const char nx_ls_saved[] = ".nx769j-com.apple.LaunchServices-33554481-v2.csstore";
#endif

static int
nx769j_ls_check_original(vnode_t file)
{
    struct vnode_attr va;
    vfs_context_t ctx = vfs_context_current();
    VATTR_INIT(&va);
    VATTR_WANTED(&va, va_fileid);
    VATTR_WANTED(&va, va_nlink);
    VATTR_WANTED(&va, va_uid);
    VATTR_WANTED(&va, va_gid);
    VATTR_WANTED(&va, va_mode);
    VATTR_WANTED(&va, va_data_size);
    int error = vnode_getattr(file, &va, ctx);
    if (error) return error;
    if (!VATTR_IS(&va, va_fileid, nx_ls_original_id) || !VATTR_IS(&va, va_nlink, 1) ||
        !VATTR_IS(&va, va_uid, 501) || !VATTR_IS(&va, va_gid, 501) ||
        !VATTR_IS_SUPPORTED(&va, va_mode) || (va.va_mode & 07777) != 0660 ||
        !VATTR_IS(&va, va_data_size, nx_ls_original_size) ||
        !nx_ls_original_size || nx_ls_original_size > 64 * 1024 * 1024) return ESTALE;

    const unsigned chunk = 16384;
    uint8_t *buf = kalloc_data(chunk, Z_WAITOK);
    if (!buf) return ENOMEM;
    SHA256_CTX hash;
    uint8_t digest[32];
    SHA256_Init(&hash);
    for (uint32_t off = 0; off < nx_ls_original_size; off += chunk) {
        uint32_t n = nx_ls_original_size - off;
        if (n > chunk) n = chunk;
        int resid = 0;
        error = vn_rdwr(UIO_READ, file, (caddr_t)buf, (int)n, off, UIO_SYSSPACE,
            IO_NOAUTH, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
        if (!error && resid) error = EIO;
        if (error) break;
        SHA256_Update(&hash, buf, n);
    }
    SHA256_Final(digest, &hash);
    kfree_data(buf, chunk);
    if (!error && memcmp(digest, nx_ls_original_digest, sizeof(digest))) return EAUTH;
    return error;
}

static int
nx769j_ls_find_original(vnode_t root, vnode_t *dir_out, vnode_t *file_out)
{
    *dir_out = NULLVP;
    *file_out = NULLVP;
    static const char *const parts[] = {"mobile", "Containers", "Data", "InternalDaemon", NULL};
    struct nx769j_ls_scan *scan = kalloc_data(sizeof(*scan), Z_WAITOK | Z_ZERO);
    if (!scan) return ENOMEM;
    vnode_t parent = NULLVP, target = NULLVP;
    unsigned count = 0;
    int error = nx769j_ram_dirs(root, parts, &parent);
    if (!error) error = nx769j_ls_names(parent, scan, true, &count);
    // Finish the complete bounded enumeration before making any change.
    // A second main store or an incomplete listing invalidates the trial.
    for (unsigned i = 0; !error && i < count; ++i) {
        const char *const path[] = {scan->containers[i].name, "Library", "Caches", NULL};
        vnode_t dir = NULLVP;
        error = nx769j_ram_dirs(parent, path, &dir);
        if (error == ENOENT) {
            error = 0;
            continue;
        }
        if (error) break;
        unsigned found = 0;
        error = nx769j_ls_names(dir, scan, false, &found);
        if (!error && found) {
            if (target || found != 1 || strcmp(scan->files[0].name, nx_ls_store) ||
                scan->files[0].ino != nx_ls_original_id) {
                error = ESTALE;
            } else {
                target = dir;
                dir = NULLVP;
            }
        }
        if (dir) vnode_put(dir);
    }
    if (!error && !target) error = ENOENT;
    vnode_t file = NULLVP;
    if (!error) error = nx769j_ram_child(target, nx_ls_store, false, &file);
    if (!error) error = nx769j_ls_check_original(file);
    if (error) {
        if (file) vnode_put(file);
        if (target) vnode_put(target);
    } else {
        *dir_out = target;
        *file_out = file;
    }
    if (parent) vnode_put(parent);
    kfree_data(scan, sizeof(*scan));
    return error;
}
