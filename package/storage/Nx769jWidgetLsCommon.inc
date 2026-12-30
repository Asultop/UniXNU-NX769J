// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included by one of the two independently guarded pre-launch LS profiles.
// The caller binds the transport and supplies both exact file identities.
#if defined(NX769J_WIDGET_LS_SHADOW) == defined(NX769J_WIDGET_LS_PERSIST)
#error "Select one widget registration profile"
#endif
#if defined(NX769J_WIDGET_LS_PERSIST)
#define NX_WIDGET_EXTENTS 8
#define NX_WIDGET_LIMIT NX_HFS_BLOCKS
#else
#define NX_WIDGET_EXTENTS 2
#define NX_WIDGET_LIMIT 786432u
#endif

struct nx_widget_store {
    const char *name, *saved;
    uint32_t id, bytes;
    struct { uint32_t block, count; } extents[NX_WIDGET_EXTENTS];
    uint8_t digest[32];
};

static int
nx_widget_identity(vnode_t vp, mount_t mp, uint32_t id, uint32_t parent,
    const struct nx_widget_store *file)
{
    if (!vp || vnode_mount(vp) != mp || vnode_isvroot(vp) || vnode_mountedhere(vp) ||
        (file ? !vnode_isreg(vp) || vnode_isnamedstream(vp) : !vnode_isdir(vp))) return EXDEV;
    vfs_context_t ctx = vfs_context_current();
    int error = vnode_authorize(vp, NULLVP, file ? KAUTH_VNODE_READ_DATA : KAUTH_VNODE_SEARCH, ctx);
    if (error) return error;
    struct vnode_attr va;
    VATTR_INIT(&va);
    VATTR_WANTED(&va, va_fileid);
    VATTR_WANTED(&va, va_linkid);
    VATTR_WANTED(&va, va_parentid);
    VATTR_WANTED(&va, va_uid);
    VATTR_WANTED(&va, va_gid);
    if (file) {
        VATTR_WANTED(&va, va_mode);
        VATTR_WANTED(&va, va_nlink);
        VATTR_WANTED(&va, va_data_size);
        VATTR_WANTED(&va, va_data_alloc);
    }
    error = vnode_getattr(vp, &va, ctx);
    if (error) return error;
    if (!VATTR_IS(&va, va_fileid, id) || !VATTR_IS(&va, va_linkid, id) ||
        !VATTR_IS(&va, va_parentid, parent) || !VATTR_IS(&va, va_uid, 501) ||
        !VATTR_IS(&va, va_gid, 501)) return ESTALE;
    if (file && (!VATTR_IS_SUPPORTED(&va, va_mode) || (va.va_mode & 07777) != 0660 ||
        !VATTR_IS(&va, va_nlink, 1) || !VATTR_IS(&va, va_data_size, file->bytes) ||
        !VATTR_IS(&va, va_data_alloc, (file->bytes + 4095u) & ~4095u))) return ESTALE;
    return 0;
}

static int
nx_widget_cache(vnode_t root, mount_t mp, vnode_t *cache)
{
    // The daemon container has a private name. Resolve it by its catalog
    // identity and check its parent in the same authorized directory walk.
    static const struct { const char *name; uint32_t id; } path[] = {
        {"mobile",53}, {"Containers",281}, {"Data",291}, {"InternalDaemon",294},
        {NULL,6728}, {"Library",6730}, {"Caches",6732}
    };
    vnode_t dir = root;
    uint32_t parent = 2;
    for (unsigned i = 0; i < sizeof(path)/sizeof(path[0]); ++i) {
        vnode_t next = NULLVP;
        int error = path[i].name ? nx769j_ram_child(dir, path[i].name, true, &next) :
            VFS_VGET(mp, path[i].id, &next, vfs_context_current());
        if (!error) error = nx_widget_identity(next, mp, path[i].id, parent, NULL);
        if (dir != root) vnode_put(dir);
        if (error) {
            if (next) vnode_put(next);
            return error;
        }
        parent = path[i].id;
        dir = next;
    }
    *cache = dir;
    return 0;
}

static int
nx_widget_check(vnode_t vp, mount_t mp, const struct nx_widget_store *file, uint8_t *buf)
{
    int error = nx_widget_identity(vp, mp, file->id, 6732, file);
    if (error) return error;
    vfs_context_t ctx = vfs_context_current();
    const int sector = vfs_devblocksize(mp);
    if (sector != 512 && sector != 4096) return EXDEV;
    unsigned pos = 0;
    for (unsigned i = 0; i < NX_WIDGET_EXTENTS && pos < file->bytes; ++i) {
        const unsigned block = file->extents[i].block;
        const unsigned count = file->extents[i].count;
        if (!count || block >= NX_WIDGET_LIMIT || count > NX_WIDGET_LIMIT - block) return ESTALE;
        const size_t remaining = file->bytes - pos;
        size_t run = 0;
        daddr64_t physical = -1;
        error = VNOP_BLOCKMAP(vp, pos, remaining, &physical, &run, NULL, VNODE_READ, ctx);
        if (error) return error;
        if (physical != (daddr64_t)block * (4096 / sector) ||
            run != MIN(remaining, (size_t)count * 4096)) return ESTALE;
        pos += (unsigned)run;
    }
    if (pos != file->bytes) return ESTALE;

    SHA256_CTX hash;
    uint8_t digest[32];
    SHA256_Init(&hash);
    for (pos = 0; pos < file->bytes; pos += 16384) {
        const unsigned n = MIN(file->bytes - pos, 16384u);
        int resid = 0;
        error = vn_rdwr(UIO_READ, vp, (caddr_t)buf, (int)n, pos, UIO_SYSSPACE,
            0, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
        if (!error && resid) error = EIO;
        if (error) break;
        SHA256_Update(&hash, buf, n);
    }
    SHA256_Final(digest, &hash);
    if (!error && memcmp(digest, file->digest, sizeof(digest))) return EAUTH;
    return error;
}

static int
nx_widget_expect(vnode_t dir, const char *name, vnode_t expected)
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

// The init thread has no userspace peer before exec. Keep both names
// relative to the same checked descriptor and use normal rename authorization.
static int
nx_widget_move(proc_t p, user_addr_t scratch, vnode_t root, mount_t mp, vnode_t dir,
    vnode_t vp, const struct nx_widget_store *file, bool reverse, unsigned *moved)
{
    const char *from = reverse ? file->saved : file->name;
    const char *to = reverse ? file->name : file->saved;
    vfs_context_t ctx = vfs_context_current();
    struct renameatx_np_args request = {.from = scratch + 0xc00, .to = scratch + 0xd00,
        .flags = RENAME_EXCL | RENAME_NOFOLLOW_ANY | RENAME_RESOLVE_BENEATH};
    int error = copyout(from, request.from, strlen(from) + 1);
    if (!error) error = copyout(to, request.to, strlen(to) + 1);
    if (error) return error;

    struct nameidata nd;
    struct vnode_attr va;
    int32_t fd, result = 0;
    NDINIT(&nd, LOOKUP, OP_OPEN, USEDVP | NOCROSSMOUNT, UIO_SYSSPACE, CAST_USER_ADDR_T("."), ctx);
    nd.ni_dvp = dir;
    nd.ni_flag |= NAMEI_NOFOLLOW_ANY | NAMEI_RESOLVE_BENEATH;
    VATTR_INIT(&va);
    error = open1(ctx, &nd, O_RDONLY | O_DIRECTORY | O_NOFOLLOW_ANY | O_CLOEXEC,
        &va, NULL, NULL, &fd, AUTH_OPEN_NOAUTHFD);
    if (error) return error;
    vnode_t bound = NULLVP;
    error = file_vnode(fd, &bound);
    if (!error) {
        vnode_t current = NULLVP;
        if (bound != dir) error = EXDEV;
        if (!error) error = nx_widget_cache(root, mp, &current);
        if (!error && current != dir) error = ESTALE;
        if (current) vnode_put(current);
        if (!error) error = nx_widget_identity(vp, mp, file->id, 6732, file);
        if (!error) error = nx_widget_expect(dir, from, vp);
        if (!error) error = nx_widget_expect(dir, to, NULLVP);
        if (!error) error = nx_widget_mount(root, mp);
        if (!error) {
            request.fromfd = request.tofd = fd;
            // Even a failing syscall can leave the name changed. Keep this
            // attempt pending until the entire original pair is verified.
            if (!reverse) ++*moved;
            error = renameatx_np(p, &request, &result);
            if (!error) error = nx_widget_expect(dir, to, vp);
            if (!error) error = nx_widget_expect(dir, from, NULLVP);
        }
        file_drop(fd);
    }
    int closed = close_nocancel(p, vfs_context_ucred(ctx), fd);
    return error ? error : closed;
}

static int
nx_widget_pair(vnode_t root, mount_t mp, vnode_t dir, vnode_t files[2], uint8_t *buf,
    const struct nx_widget_store stores[2], unsigned saved_count)
{
    vnode_t current = NULLVP;
    int error = nx_widget_mount(root, mp);
    if (!error) error = nx_widget_cache(root, mp, &current);
    if (!error && current != dir) error = ESTALE;
    if (current) vnode_put(current);
    for (unsigned i = 0; !error && i < 2; ++i) {
        const struct nx_widget_store *file = &stores[i];
        const bool saved = i < saved_count;
        error = nx_widget_expect(dir, saved ? file->saved : file->name, files[i]);
        if (!error) error = nx_widget_expect(dir, saved ? file->name : file->saved, NULLVP);
        if (!error) error = nx_widget_check(files[i], mp, file, buf);
    }
    return error ? error : nx_widget_mount(root, mp);
}

#undef NX_WIDGET_LIMIT
#undef NX_WIDGET_EXTENTS
