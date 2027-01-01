// SPDX-License-Identifier: BSD-2-Clause-Patent
// Apple decmpfs V3 callbacks for the validated resident HFSX Data mount.
#if (!defined(NX769J_HFS_SHADOW) && !defined(NX769J_HFS_16G)) || \
    (defined(NX769J_HFS_SHADOW) && NX769J_HFS_SHADOW != 1) || \
    (defined(NX769J_HFS_16G) && (NX769J_HFS_16G != 1 || defined(NX769J_HFS_BV4_PROBE))) || \
    (!defined(NX769J_FUXI_SHADOW) && (!defined(NX769J_RESIDENT_IO) || NX769J_RESIDENT_IO != 1)) || \
    defined(NX769J_HFS_EXPLICIT_D) || defined(NX769J_HFS_SESSION_TRIAL) || \
    defined(NX769J_HFS_LS_REBUILD) || defined(NX769J_HFS_LS_ARCHIVE) || defined(NX769J_HFS_PERSONA_ARCHIVE)
#error "The bv41 reader requires ordinary shadow or 16 GiB HFSX"
#endif
#include "Nx769jBv41.inc"

static uint64_t nx_bv4_mount;
static uint32_t nx_bv4_started;

static bool
nx_bv4_volume(vnode_t vp)
{
    uint64_t id = __atomic_load_n(&nx_bv4_mount, __ATOMIC_ACQUIRE);
    if (!id || !vp || !vnode_isreg(vp) || vnode_isnamedstream(vp)) return false;
    // The caller holds the vnode iocount. Never cache a borrowed mount pointer.
    mount_t mp = vnode_mount(vp);
    return mp && vfs_mount_id(mp) == id;
}

static bool
nx_bv4_target(vnode_t vp, uint32_t kind)
{
    return (kind == 15 || kind == 16) && nx_bv4_volume(vp);
}

static int
nx_bv4_clip(uint64_t size, off_t off, user_ssize_t *length)
{
    if (off < 0 || *length < 0) return EINVAL;
    uint64_t left = (uint64_t)off < size ? size - (uint64_t)off : 0;
    if ((uint64_t)*length > left) *length = (user_ssize_t)left;
    return 0;
}

// HFS interprets ENOSPC as a failed UPL map and EAGAIN as lock contention.
// Reserve both signals for the outer page-in code. A fork read is ordinary IO.
static int
nx_bv4_io_error(int error)
{
    return error == ENOSPC || error == EAGAIN ? EIO : error;
}

extern uint32_t nx769j_hfs_bv4_fileid(vnode_t);

static void
nx_bv4_report(vnode_t vp, uint32_t kind, const char *op, off_t off, uint64_t bytes, int error)
{
    static uint32_t successes, failures;
    uint32_t *counter = error ? &failures : &successes;
    if (__atomic_fetch_add(counter, 1u, __ATOMIC_RELAXED) >= 64) return;
    char name[32] = {0};
    proc_selfname(name, sizeof(name));
    printf("NX769J HFSX bv41 op=%s ino=%u type=%u pid=%d proc=%s off=%lld bytes=%llu err=%d\n",
        op, nx769j_hfs_bv4_fileid(vp), kind, proc_selfpid(), name,
        (long long)off, (unsigned long long)bytes, error);
}

struct nx_bv4_cookie {
    vnode_t vp;
    vfs_context_t ctx;
    size_t bytes;
};

static int
nx_bv4_read(void *arg, uint32_t offset, void *out, uint32_t n)
{
    const struct nx_bv4_cookie *cookie = arg;
    if (!cookie || !out || !n || offset >= cookie->bytes || n > cookie->bytes - offset) return EIO;
    UIO_STACKBUF(storage, 1);
    uio_t uio = uio_createwithbuffer(1, offset, UIO_SYSSPACE, UIO_READ, storage, sizeof(storage));
    if (!uio) return ENOMEM;
    int error = uio_addiov(uio, CAST_USER_ADDR_T(out), n);
    if (error) return nx_bv4_io_error(error);
    size_t ignored = 0;
    error = vn_getxattr(cookie->vp, XATTR_RESOURCEFORK_NAME, uio, &ignored,
        XATTR_NODEFAULT, cookie->ctx);
    if (error) return nx_bv4_io_error(error);
    return uio_resid(uio) || uio_offset(uio) != (off_t)offset + n ? EIO : 0;
}

static int
nx_bv4_access(vnode_t vp, vfs_context_t ctx, decmpfs_header *hdr, off_t off,
    user_ssize_t length, int count, decmpfs_vector *vec, uint64_t *done, bool validate)
{
    if (done) *done = 0;
    if (!hdr || !ctx || ctx != decmpfs_ctx || hdr->compression_magic != DECMPFS_MAGIC ||
        !nx_bv4_target(vp, hdr->compression_type)) return ENOTSUP;
    uint64_t size = decmpfs_get_uncompressed_size(hdr);
    if (!size || size > NX_BV4_MAX || hdr->attr_size < sizeof(decmpfs_disk_header) ||
        hdr->attr_size > MAX_DECMPFS_XATTR_SIZE) return EINVAL;
    size_t extra = hdr->attr_size - sizeof(decmpfs_disk_header);
    struct nx_bv4_cookie cookie = {vp, ctx, 0};
    struct nx_bv4_source source = {nx_bv4_read, &cookie, 0};
    bool external = hdr->compression_type == 16;
    if (external) {
        if (extra) return EIO;
        int e = vn_getxattr(vp, XATTR_RESOURCEFORK_NAME, NULL, &cookie.bytes, XATTR_NODEFAULT, ctx);
        if (e) return nx_bv4_io_error(e);
        source.bytes = cookie.bytes;
    } else if (!extra || size > NX_BV4_PIECE) {
        return EIO;
    }
    struct nx_bv4_work *work = kalloc_data(sizeof(*work), Z_WAITOK);
    if (!work) return ENOMEM;
    int error;
    if (validate) {
        error = external ? nx_bv4_plan(&source, size, work) :
            nx_bv4_decode(hdr->attr_bytes, extra, (size_t)size, work->output);
    } else {
        error = nx_bv4_fetch(hdr->compression_type, external ? NULL : hdr->attr_bytes, extra,
            size, external ? &source : NULL, off, length, count, vec, done, work);
    }
    kfree_data(work, sizeof(*work));
    return error;
}

static int
nx_bv4_validate(vnode_t vp, vfs_context_t ctx, decmpfs_header *hdr)
{
    int error = nx_bv4_access(vp, ctx, hdr, 0, 0, 0, NULL, NULL, true);
    if (hdr && nx_bv4_target(vp, hdr->compression_type))
        nx_bv4_report(vp, hdr->compression_type, "validate", 0, 0, error);
    return error;
}

static int
nx_bv4_fetch_callback(vnode_t vp, vfs_context_t ctx, decmpfs_header *hdr,
    off_t offset, user_ssize_t n, int count, decmpfs_vector *vec, uint64_t *done)
{
    int error = nx_bv4_access(vp, ctx, hdr, offset, n, count, vec, done, false);
    if (hdr && nx_bv4_target(vp, hdr->compression_type))
        nx_bv4_report(vp, hdr->compression_type, "fetch", offset, done ? *done : 0, error);
    return error;
}

// Both slots share a typed table for the kernel's lifetime. The identity
// check is enabled only once both registrations succeed. No free callback.
static decmpfs_registration nx_bv4_ops = {
    .decmpfs_registration = DECMPFS_REGISTRATION_VERSION_V3,
    .validate = nx_bv4_validate,
    .fetch = nx_bv4_fetch_callback,
};

#if defined(NX769J_HFS_BV4_PROBE) && NX769J_HFS_BV4_PROBE == 1
#include "Nx769jHfsReadProbe.inc"
#endif

int nx769j_hfs_bv4_start(mount_t mp);
int
nx769j_hfs_bv4_start(mount_t mp)
{
    if (!mp || !decmpfs_ctx || strcmp(vfs_statfs(mp)->f_fstypename, "hfs") ||
        !(vfs_flags(mp) & MNT_JOURNALED)) return EINVAL;
    uint64_t id = vfs_mount_id(mp);
    if (!id) return EINVAL;
    if (__atomic_exchange_n(&nx_bv4_started, 1u, __ATOMIC_ACQ_REL)) return EALREADY;
#ifdef NX769J_FUXI_SHADOW
    // Fuxi already loads AppleFSCompression. Bind this reader only to
    // the validated Data mount. Never replace a system-wide provider.
    if (!registration_valid(&nx_bv4_ops) || !nx_bv4_ops.fetch) return EINVAL;
#else
    int error = register_decmpfs_decompressor(15, &nx_bv4_ops);
    if (!error) {
        error = register_decmpfs_decompressor(16, &nx_bv4_ops);
        // An ambiguous partial registration must remain inert and fail closed.
        if (error && unregister_decmpfs_decompressor(15, &nx_bv4_ops)) return EIO;
    }
    if (error) {
        __atomic_store_n(&nx_bv4_started, 0u, __ATOMIC_RELEASE);
        return error;
    }
#endif
    __atomic_store_n(&nx_bv4_mount, id, __ATOMIC_RELEASE);
#if defined(NX769J_HFS_BV4_PROBE) && NX769J_HFS_BV4_PROBE == 1
    nx_bv4_probe(mp);
#endif
    return 0;
}
