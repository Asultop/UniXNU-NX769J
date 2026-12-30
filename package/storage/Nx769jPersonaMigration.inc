// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included in kern_exec.c only for the private, single-volume migration.
#if NX769J_HFS_PERSONA_ARCHIVE != 1 || defined(NX769J_HFS_SHADOW) || defined(NX769J_HFS_SESSION_TRIAL)
#error "Manifest archival requires the physical HFSX transport"
#endif
#include "Nx769jPersonaArchive.h"
#include "Nx769jPersonaRecovery.h"

extern int nx769j_hfs_physical_active(void);

struct nx_pa_handles {
    vnode_t dir, session, live, saved;
};

static void
nx_pa_drop(struct nx_pa_handles *h)
{
    if (h->saved) vnode_put(h->saved);
    if (h->live) vnode_put(h->live);
    if (h->session) vnode_put(h->session);
    if (h->dir) vnode_put(h->dir);
    *h = (struct nx_pa_handles){0};
}

static int
nx_pa_lookup(vnode_t parent, const char *name, bool directory, vnode_t *vp,
    struct nx_pa_node *node)
{
    int error = nx769j_ram_child(parent, name, directory, vp);
    if (error) {
        node->error = error;
        return error;
    }
    struct vnode_attr va;
    VATTR_INIT(&va);
    VATTR_WANTED(&va, va_uid);
    VATTR_WANTED(&va, va_mode);
    VATTR_WANTED(&va, va_fileid);
    VATTR_WANTED(&va, va_acl);
    VATTR_WANTED(&va, va_flags);
    if (!directory) {
        VATTR_WANTED(&va, va_nlink);
        VATTR_WANTED(&va, va_data_size);
    }
    error = vnode_getattr(*vp, &va, vfs_context_current());
    bool no_acl = VATTR_IS(&va, va_acl, NULL);
    if (VATTR_IS_NOT(&va, va_acl, NULL)) kauth_acl_free(va.va_acl);
    if (error) return error;
    if (!VATTR_IS(&va, va_uid, 0) || !no_acl ||
        !VATTR_IS(&va, va_flags, 0) || !VATTR_IS_SUPPORTED(&va, va_mode) ||
        !VATTR_IS_SUPPORTED(&va, va_fileid)) return EACCES;
    if (!directory && (!VATTR_IS(&va, va_nlink, 1) ||
        !VATTR_IS_SUPPORTED(&va, va_data_size))) return EINVAL;
    node->kind = directory ? NX_PA_DIRECTORY : NX_PA_REGULAR;
    node->volume = nx_recovery.volume;
    node->id = va.va_fileid;
    node->uid = va.va_uid;
    node->mode = va.va_mode;
    node->links = directory ? 0 : va.va_nlink;
    node->bytes = directory ? 0 : va.va_data_size;
    return nx_pa_check_node(node, nx_recovery.volume, node->kind);
}

static int
nx_pa_match(vnode_t vp, uint64_t size, const uint8_t digest[32])
{
    if (!size || size > 65536) return EINVAL;
    vfs_context_t ctx = vfs_context_current();
    uint8_t *data = kalloc_data(size, Z_WAITOK);
    if (!data) return ENOMEM;
    int resid = 0;
    int error = vn_rdwr(UIO_READ, vp, (caddr_t)data, (int)size, 0, UIO_SYSSPACE,
        IO_NOAUTH, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
    if (!error && resid) error = EIO;
    if (!error) {
        SHA256_CTX context;
        uint8_t actual[SHA256_DIGEST_LENGTH];
        SHA256_Init(&context);
        SHA256_Update(&context, data, (unsigned)size);
        SHA256_Final(actual, &context);
        if (memcmp(actual, digest, sizeof(actual))) error = EAUTH;
    }
    for (size_t i = 0; i < size; ++i) ((volatile uint8_t *)data)[i] = 0;
    kfree_data(data, size);
    return error;
}

// The mount and seed have already passed nx769j_hfs_validate. Every lookup
// stays on that mount. The disk mutex is released before every VFS operation.
static __attribute__((noinline)) int
nx_pa_snapshot(vnode_t root, struct nx_pa_handles *h, struct nx_pa_view *v)
{
    *v = (struct nx_pa_view){0};
    if (!nx769j_desktop_arg("nx-hfs-hi", (uint32_t)(nx_recovery.volume >> 32)) ||
        !nx769j_desktop_arg("nx-hfs-lo", (uint32_t)nx_recovery.volume) ||
        !nx769j_hfs_physical_active() || vfs_isrdonly(vnode_mount(root)) ||
        !(vfs_flags(vnode_mount(root)) & MNT_JOURNALED)) return EROFS;
    v->writable_journaled_hfsx = true;
    int error = nx_pa_lookup(root, "keybags", true, &h->dir, &v->directory);
    if (error) return error;
    if (v->directory.id != nx_recovery.directory) return EAUTH;
    error = nx_pa_lookup(h->dir, "usersession.kb", false, &h->session, &v->session);
    if (error) return error;
    error = nx_pa_lookup(h->dir, "persona.kb", false, &h->live, &v->live);
    if (error && !(error == ENOENT && !h->live)) return error;
    error = nx_pa_lookup(h->dir, ".nx769j-persona.kb", false, &h->saved, &v->saved);
    if (error && !(error == ENOENT && !h->saved)) return error;
    struct nx_pa_node *old = h->saved ? &v->saved : &v->live;
    if (old->id != nx_recovery.original || old->bytes != nx_original_size) return EAUTH;
    error = nx_pa_match(h->saved ? h->saved : h->live, old->bytes, nx_original_digest);
    if (error) return error;
    old->identity = NX_PA_ORIGINAL;
    if (v->session.id != nx_recovery.session || v->session.bytes != nx_session_size)
        return EAUTH;
    error = nx_pa_match(h->session, v->session.bytes, nx_session_digest);
    // Only a separate review can identify the native replacement. Preserve
    // both leaves and require the ordinary persistent image for later boots.
    if (!error && h->saved && h->live) return EEXIST;
    if (!error) v->trusted_path = true;
    return error;
}

static __attribute__((noinline)) int
nx769j_archive_session(proc_t p, user_addr_t scratch, vnode_t root)
{
    struct nx_pa_handles h = {0};
    struct nx_pa_view v;
    int error = nx_pa_snapshot(root, &h, &v);
    struct nx_pa_run run = nx_pa_begin(nx_recovery, error ? NULL : &v);
    if (!error) {
        while (run.next == NX_PA_FULL_SOURCE || run.next == NX_PA_MOVE_AND_CLOSE ||
            run.next == NX_PA_FULL_DIRECTORY) {
            int close_error = 0, op;
            int prior = run.error;
            bool move = run.next == NX_PA_MOVE_AND_CLOSE;
            if (move) {
                op = nx769j_move_exclusive(p, scratch, h.dir, "persona.kb", &close_error);
            } else {
                vnode_t target = run.next == NX_PA_FULL_SOURCE ? h.live : h.dir;
                op = VNOP_IOCTL(target, F_FULLFSYNC, NULL, 0, vfs_context_current());
            }
            struct nx_pa_handles next = {0};
            int check = nx_pa_snapshot(root, &next, &v);
            nx_pa_drop(&h);
            h = next;
            if (move) nx_pa_after_close(&run, op, close_error, check ? NULL : &v);
            else nx_pa_after_full(&run, op, check ? NULL : &v);
            if (check) {
                error = prior ? prior : (op ? op : (close_error ? close_error : check));
                printf("NX769J HFSX recheck status=%d op=%d close=%d\n", check, op, close_error);
                break;
            }
        }
        if (!error) error = run.error;
        if (!error && run.next != NX_PA_WAIT_NATIVE) error = EIO;
    }
    nx_pa_drop(&h);
    printf("NX769J HFSX archive state=%s status=%d\n",
        error ? "stopped" : "await-native", error);
    return error;
}
