// SPDX-License-Identifier: BSD-2-Clause-Patent
// Quarantine the exact expired Up Next cache before chronod starts.
// Never touch events, configuration, placeholders or preferences.
#if defined(NX769J_WIDGET_LS_PERSIST)
#if NX769J_WIDGET_LS_PERSIST != 1 || !defined(NX_WIDGET_PERSIST_CALENDAR) || \
    !defined(NX769J_HFS_16G) || NX769J_HFS_16G != 1 || defined(NX769J_HFS_SHADOW) || \
    defined(NX769J_CALENDAR_CACHE) || defined(NX769J_WIDGET_REFRESH)
#error "Calendar recovery requires the guarded physical widget repair"
#endif
#define NX_CAL_SNAPSHOT_ID 59724
#else
#define NX_CAL_SNAPSHOT_ID 53538
#if !defined(NX769J_HFS_SHADOW) || NX769J_HFS_SHADOW != 1 || \
    !defined(NX769J_HFS_BV4) || NX769J_HFS_BV4 != 1 || \
    !defined(NX769J_APFS_APP_ALIAS) || NX769J_APFS_APP_ALIAS != 1 || \
    defined(NX769J_HFS_SESSION_TRIAL) || defined(NX769J_HFS_LS_REBUILD) || \
    defined(NX769J_HFS_LS_ARCHIVE) || defined(NX769J_HFS_PERSONA_ARCHIVE) || \
    defined(NX769J_HFS_EXPLICIT_D) || defined(NX769J_HFS_16G) || \
    defined(NX_HFS_HOST_GEOMETRY) || defined(NX769J_LS_R281_SLOT) || defined(NX769J_HFS_BV4_PROBE)
#error "Calendar recovery requires a dedicated HFSX shadow"
#endif
#if defined(NX769J_WIDGET_REFRESH)
#if NX769J_WIDGET_REFRESH != 1 || defined(NX769J_CALENDAR_CACHE) || \
    !defined(NX769J_WIDGET_LS_SHADOW) || NX769J_WIDGET_LS_SHADOW != 1 || \
    !defined(NX769J_HFS_SHADOW_GROW) || NX769J_HFS_SHADOW_GROW != 1 || \
    !defined(NX769J_RESIDENT_IO) || NX769J_RESIDENT_IO != 1 || \
    !defined(NX769J_D94_RUNTIME) || NX769J_D94_RUNTIME != 1 || \
    !defined(NX769J_HFS_PREBOOT) || NX769J_HFS_PREBOOT != 1 || \
    !defined(NX769J_APP_DIRECTORY) || NX769J_APP_DIRECTORY != 1 || \
    (defined(NX769J_HFS_SHADOW_PACK) && NX769J_HFS_SHADOW_PACK != 1)
#error "Calendar recovery requires widget registration on the grown shadow"
#endif
#elif !defined(NX769J_CALENDAR_CACHE) || NX769J_CALENDAR_CACHE != 1 || \
    defined(NX769J_HFS_SHADOW_GROW) || defined(NX769J_WIDGET_LS_SHADOW) || defined(NX769J_HFS_SHADOW_PACK)
#error "Calendar recovery requires the original standalone shadow or the widget trial"
#endif

extern int nx769j_hfs_shadow_active(void);
#endif
#if defined(NX769J_WIDGET_REFRESH) || defined(NX769J_WIDGET_LS_PERSIST)
#define NX_CAL_PAIRED 1
#endif

static const char nx_cal_kind[] = "com.apple.CalendarWidget.CalendarUpNextWidget";
static const char nx_cal_saved[] = ".nx769j-com.apple.CalendarWidget.CalendarUpNextWidget";
struct nx_cal_piece {
    uint32_t ino, parent, bytes;
    uint8_t sha[32];
};
static const struct nx_cal_piece nx_cal_pieces[] = {
    {29447, 26898, 18744, {0x28,0x09,0xbb,0x58,0xc4,0xc0,0xd0,0x28,0xc1,0xef,0x0b,0xb9,0x6d,0xfc,0xf3,0x17,
                          0x6a,0xd4,0x35,0x2d,0x35,0x15,0x07,0xc0,0xbb,0xfc,0x04,0xe3,0x01,0x10,0x80,0xa2}},
    {NX_CAL_SNAPSHOT_ID, 30369, 19864, {0x8d,0xdd,0x8d,0xfc,0x78,0xa0,0x9e,0xd9,0xef,0xcf,0x24,0x2e,0xc1,0x79,0x53,0x56,
                          0xf7,0xd2,0xf8,0x48,0xa0,0x29,0x1c,0x1a,0x3f,0x32,0xc3,0xd5,0xb9,0x28,0x91,0x66}},
    {30374, 30369, 19864, {0xe8,0x9d,0x98,0x9c,0x2e,0xb3,0x83,0xe0,0xcb,0xea,0xc7,0xa0,0x4d,0xe5,0x2e,0x18,
                          0xc1,0xd3,0xe3,0xf4,0xc4,0x6e,0x67,0xb1,0x2f,0x51,0xd1,0x58,0x9f,0xef,0x37,0x00}},
};

static int
nx_cal_check_file(mount_t mp, const struct nx_cal_piece *piece, uint8_t *buf)
{
    vfs_context_t ctx = vfs_context_current();
    vnode_t file = NULLVP;
    int error = VFS_VGET(mp, piece->ino, &file, ctx);
    if (error) return error;
    struct vnode_attr va;
    VATTR_INIT(&va);
    VATTR_WANTED(&va, va_uid);
    VATTR_WANTED(&va, va_gid);
    VATTR_WANTED(&va, va_fileid);
    VATTR_WANTED(&va, va_parentid);
    VATTR_WANTED(&va, va_nlink);
    VATTR_WANTED(&va, va_data_size);
#if defined(NX_CAL_PAIRED)
    VATTR_WANTED(&va, va_linkid);
#endif
    if (!vnode_isreg(file) || vnode_mount(file) != mp || vnode_isnamedstream(file)) {
        error = EXDEV;
    }
#if defined(NX_CAL_PAIRED)
    if (!error && (vnode_isvroot(file) || vnode_mountedhere(file))) error = EXDEV;
    if (!error) error = vnode_authorize(file, NULLVP, KAUTH_VNODE_READ_DATA, ctx);
#endif
    if (!error) error = vnode_getattr(file, &va, ctx);
#if defined(NX_CAL_PAIRED)
    if (!error && !VATTR_IS(&va, va_linkid, piece->ino)) error = ESTALE;
#endif
    if (!error && (!VATTR_IS(&va, va_fileid, piece->ino) ||
        !VATTR_IS(&va, va_parentid, piece->parent) || !VATTR_IS(&va, va_nlink, 1) ||
        !VATTR_IS(&va, va_uid, 501) || !VATTR_IS(&va, va_gid, 501) ||
        !VATTR_IS(&va, va_data_size, piece->bytes))) error = ESTALE;
    if (!error) {
        SHA256_CTX hash;
        uint8_t digest[32];
        SHA256_Init(&hash);
        for (unsigned pos = 0; !error && pos < piece->bytes; pos += 4096) {
            int resid = 0;
            const unsigned n = MIN(piece->bytes - pos, 4096u);
            error = vn_rdwr(UIO_READ, file, (caddr_t)buf, n, pos, UIO_SYSSPACE,
                0, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
            if (!error && resid) error = EIO;
            if (!error) SHA256_Update(&hash, buf, n);
        }
        SHA256_Final(digest, &hash);
        if (!error && memcmp(digest, piece->sha, sizeof(digest))) error = EAUTH;
    }
    vnode_put(file);
    return error;
}

static int
nx_cal_resolve(mount_t mp, unsigned i, vnode_t *parent, vnode_t *dir, bool saved)
{
    const uint32_t id = i ? 30369 : 26898;
    const uint32_t parent_id = i ? 30368 : 26897;
    vfs_context_t ctx = vfs_context_current();
    int error = VFS_VGET(mp, parent_id, parent, ctx);
    if (error) return error;
    if (!vnode_isdir(*parent) || vnode_mount(*parent) != mp ||
        vnode_isvroot(*parent) || vnode_mountedhere(*parent)) return EXDEV;
    struct vnode_attr va;
#if defined(NX_CAL_PAIRED)
    error = vnode_authorize(*parent, NULLVP, KAUTH_VNODE_SEARCH, ctx);
    VATTR_INIT(&va);
    VATTR_WANTED(&va, va_fileid);
    VATTR_WANTED(&va, va_linkid);
    if (!error) error = vnode_getattr(*parent, &va, ctx);
    if (error) return error;
    if (!VATTR_IS(&va, va_fileid, parent_id) || !VATTR_IS(&va, va_linkid, parent_id)) return ESTALE;
#endif
    error = nx769j_ram_child(*parent, saved ? nx_cal_saved : nx_cal_kind, true, dir);
    if (error) return error;
    VATTR_INIT(&va);
#if defined(NX_CAL_PAIRED)
    error = vnode_authorize(*dir, NULLVP, KAUTH_VNODE_SEARCH, ctx);
    if (error) return error;
    VATTR_WANTED(&va, va_linkid);
#endif
    VATTR_WANTED(&va, va_fileid);
    VATTR_WANTED(&va, va_parentid);
    VATTR_WANTED(&va, va_nchildren);
    VATTR_WANTED(&va, va_uid);
    VATTR_WANTED(&va, va_gid);
    error = vnode_getattr(*dir, &va, ctx);
    if (error) return error;
#if defined(NX_CAL_PAIRED)
    if (!VATTR_IS(&va, va_linkid, id)) return ESTALE;
#endif
    if (!VATTR_IS(&va, va_fileid, id) || !VATTR_IS(&va, va_parentid, parent_id) ||
        !VATTR_IS(&va, va_nchildren, i + 1) || !VATTR_IS(&va, va_uid, 501) ||
        !VATTR_IS(&va, va_gid, 501)) return ESTALE;
    vnode_t old = NULLVP;
    error = nx769j_ram_child(*parent, saved ? nx_cal_kind : nx_cal_saved, true, &old);
    if (old) vnode_put(old);
    return error == ENOENT ? 0 : error ? error : EEXIST;
}

#if defined(NX_CAL_PAIRED)
// The caller has just verified and preserved the two original LS stores.
// Recheck the live mount and their names before touching either cache.
static int
nx_cal_ready(vnode_t root, mount_t mp)
{
    int error = nx_widget_mount(root, mp);
    vnode_t cache = NULLVP;
    if (!error) error = nx_widget_cache(root, mp, &cache);
    for (unsigned i = 0; !error && i < 2; ++i) {
        const struct nx_widget_store *store = &nx_widget_stores[i];
        vnode_t vp = NULLVP;
        error = nx_widget_expect(cache, store->name, NULLVP);
        if (!error) error = nx769j_ram_child(cache, store->saved, false, &vp);
        if (!error) error = nx_widget_identity(vp, mp, store->id, 6732, store);
        if (vp) vnode_put(vp);
    }
    if (cache) vnode_put(cache);
    return error;
}

struct nx_cal_dir { vnode_t parent, dir; };

static void
nx_cal_put(struct nx_cal_dir *entry)
{
    if (entry->dir) vnode_put(entry->dir);
    if (entry->parent) vnode_put(entry->parent);
}

static int
nx_cal_match(mount_t mp, unsigned i, const struct nx_cal_dir *entry, bool saved)
{
    struct nx_cal_dir actual = {};
    int error = nx_cal_resolve(mp, i, &actual.parent, &actual.dir, saved);
    if (!error && (actual.parent != entry->parent || actual.dir != entry->dir)) error = ESTALE;
    nx_cal_put(&actual);
    return error;
}

#if defined(NX769J_WIDGET_REFRESH)
static int
nx_cal_pair(vnode_t root, mount_t mp, const struct nx_cal_dir entries[2], bool saved, uint8_t *buf)
{
    int error = nx_cal_ready(root, mp);
    for (unsigned i = 0; !error && i < 2; ++i) error = nx_cal_match(mp, i, &entries[i], saved);
    for (unsigned i = 0; !error && i < 3; ++i) error = nx_cal_check_file(mp, &nx_cal_pieces[i], buf);
    return error ? error : nx_widget_mount(root, mp);
}
#endif

// Both names remain beneath the same verified parent. Count the attempt
// before rename since even an error can follow a namespace change.
static int __attribute__((noinline))
nx_cal_move(proc_t p, user_addr_t scratch, vnode_t root, mount_t mp,
    unsigned i, const struct nx_cal_dir *entry, bool reverse, unsigned *moved)
{
    const char *from = reverse ? nx_cal_saved : nx_cal_kind;
    const char *to = reverse ? nx_cal_kind : nx_cal_saved;
    struct renameatx_np_args args = {.from = scratch + 0xc00, .to = scratch + 0xd00,
        .flags = RENAME_EXCL | RENAME_NOFOLLOW_ANY | RENAME_RESOLVE_BENEATH};
    int error = copyout(from, args.from, strlen(from) + 1);
    if (!error) error = copyout(to, args.to, strlen(to) + 1);
    if (error) return error;
    vfs_context_t ctx = vfs_context_current();
    struct nameidata nd;
    struct vnode_attr va;
    int32_t fd, result = 0;
    NDINIT(&nd, LOOKUP, OP_OPEN, USEDVP | NOCROSSMOUNT, UIO_SYSSPACE, CAST_USER_ADDR_T("."), ctx);
    nd.ni_dvp = entry->parent;
    nd.ni_flag |= NAMEI_NOFOLLOW_ANY | NAMEI_RESOLVE_BENEATH;
    VATTR_INIT(&va);
    error = open1(ctx, &nd, O_RDONLY | O_DIRECTORY | O_NOFOLLOW_ANY | O_CLOEXEC,
        &va, NULL, NULL, &fd, AUTH_OPEN_NOAUTHFD);
    if (error) return error;
    vnode_t bound = NULLVP;
    error = file_vnode(fd, &bound);
    if (!error) {
        if (bound != entry->parent) error = EXDEV;
        if (!error && !reverse) error = nx_cal_ready(root, mp);
        if (!error) error = nx_cal_match(mp, i, entry, reverse);
        if (!error) error = nx_widget_mount(root, mp);
        if (!error) {
            args.fromfd = args.tofd = fd;
            if (!reverse) *moved = i + 1;
            error = renameatx_np(p, &args, &result);
            if (!error) error = nx_cal_match(mp, i, entry, !reverse);
        }
        file_drop(fd);
    }
    int closed = close_nocancel(p, vfs_context_ucred(ctx), fd);
    return error ? error : closed;
}
#endif

#if !defined(NX769J_WIDGET_LS_PERSIST)
static int __attribute__((noinline))
nx_cal_refresh(proc_t p, user_addr_t scratch, mount_t mp, unsigned *moved)
{
    if (!moved) return EINVAL;
    *moved = 0;
    struct timeval tv;
    microtime(&tv);
    // The pinned timeline's final entry is 2026-12-22 07:59:59 UTC.
    if (tv.tv_sec < 1797926400LL || tv.tv_sec >= 4102444800LL) return EAGAIN;
#if defined(NX_CAL_PAIRED)
    if (!p || p != vfs_context_proc(vfs_context_current()) || proc_pid(p) != 1 ||
        !scratch || scratch > UINT64_MAX - 4096) return EINVAL;
    if (!mp || !nx769j_hfs_shadow_active()) return EROFS;
    vnode_t root = NULLVP;
    int error = VFS_ROOT(mp, &root, vfs_context_current());
    if (error) return error;
    struct nx_cal_dir entries[2] = {};
    uint8_t *buf = NULL;
    error = nx_cal_ready(root, mp);
    for (unsigned i = 0; !error && i < 2; ++i)
        error = nx_cal_resolve(mp, i, &entries[i].parent, &entries[i].dir, false);
    if (!error && !(buf = kalloc_data(4096, Z_WAITOK))) error = ENOMEM;
    if (!error) error = nx_cal_pair(root, mp, entries, false, buf);
    for (unsigned i = 0; !error && i < 2; ++i)
        error = nx_cal_move(p, scratch, root, mp, i, &entries[i], false, moved);
    if (!error) error = nx_cal_pair(root, mp, entries, true, buf);
    if (error && *moved) {
        int rollback = 0;
        for (unsigned i = *moved; i-- > 0;) {
            if (!nx_cal_match(mp, i, &entries[i], false)) continue;
            int rc = nx_cal_move(p, scratch, root, mp, i, &entries[i], true, moved);
            if (rc && !rollback) rollback = rc;
        }
        if (!rollback) rollback = nx_cal_pair(root, mp, entries, false, buf);
        if (!rollback) *moved = 0;
        else error = rollback;
    }
    if (buf) kfree_data(buf, 4096);
    for (unsigned i = 0; i < 2; ++i) nx_cal_put(&entries[i]);
    vnode_put(root);
    return error;
#else
    if (!nx769j_hfs_shadow_active() || !mp || vfs_isrdonly(mp) ||
        strcmp(vfs_statfs(mp)->f_fstypename, "hfs") ||
        !(vfs_flags(mp) & MNT_JOURNALED)) return EROFS;
    vnode_t parents[2] = {}, dirs[2] = {};
    int error = nx_cal_resolve(mp, 0, &parents[0], &dirs[0], false);
    if (!error) error = nx_cal_resolve(mp, 1, &parents[1], &dirs[1], false);
    if (!error) {
        uint8_t *buf = kalloc_data(4096, Z_WAITOK);
        if (!buf) error = ENOMEM;
        for (unsigned i = 0; !error && i < 3; ++i)
            error = nx_cal_check_file(mp, &nx_cal_pieces[i], buf);
        if (buf) kfree_data(buf, 4096);
    }
    for (unsigned i = 0; !error && i < 2; ++i) {
        int closed = 0;
        if (!nx769j_hfs_shadow_active()) { error = EROFS; break; }
        error = nx769j_move_exclusive(p, scratch, parents[i], nx_cal_kind, &closed);
        if (!error) {
            ++*moved;
            vnode_t saved = NULLVP;
            error = nx769j_ram_child(parents[i], nx_cal_saved, true, &saved);
            if (!error && saved != dirs[i]) error = ESTALE;
            if (saved) vnode_put(saved);
            if (!error) error = closed;
        }
    }
    for (unsigned i = 0; i < 2; ++i) {
        if (dirs[i]) vnode_put(dirs[i]);
        if (parents[i]) vnode_put(parents[i]);
    }
    return error;
#endif
}
#endif

#undef NX_CAL_PAIRED
#undef NX_CAL_SNAPSHOT_ID
