// SPDX-License-Identifier: MIT
// Install only the validated R272 shader data in the disposable RAM shadow.
// The init thread holds the only writer before launchd. Missing entries are
// staged under a temporary name, read back, then published without replacement.
#if NX769J_AIR_SEED != 1 || !NX769J_HFS_SHADOW_GROW || !NX769J_WIDGET_LS_SHADOW || \
    !NX769J_HFS_SHADOW || defined(NX769J_HFS_16G) || defined(NX769J_AIR_CAPTURE)
#error "The optional R272 seed requires an isolated grown shadow"
#endif
#include "Nx769jAirRecord.h"
#include "NX769jAirSeedData.inc"

#define NX_AIR_SEED_COUNT (sizeof(nx_air_seeds) / sizeof(nx_air_seeds[0]))
_Static_assert(NX_AIR_SEED_COUNT && NX_AIR_SEED_COUNT <= NX_AIR_FILES, "entry limit");
_Static_assert(sizeof(nx_air_seed_data) <= NX_AIR_BYTES, "seed size");

static int
nx_air_identity(vnode_t vp, mount_t mp, uint64_t parent, uint64_t expected,
    bool directory, uint64_t *id)
{
    if (!vp || vnode_mount(vp) != mp || vnode_isvroot(vp) || vnode_mountedhere(vp) ||
        (directory ? !vnode_isdir(vp) : !vnode_isreg(vp) || vnode_isnamedstream(vp))) return EXDEV;
    struct vnode_attr va;
    VATTR_INIT(&va);
    VATTR_WANTED(&va, va_fileid);
    VATTR_WANTED(&va, va_linkid);
    VATTR_WANTED(&va, va_parentid);
    VATTR_WANTED(&va, va_uid);
    VATTR_WANTED(&va, va_gid);
    VATTR_WANTED(&va, va_mode);
    if (!directory) VATTR_WANTED(&va, va_nlink);
    int error = vnode_getattr(vp, &va, vfs_context_current());
    if (error) return error;
    if (!VATTR_IS_SUPPORTED(&va, va_fileid) || va.va_fileid <= 2 ||
        !VATTR_IS(&va, va_linkid, va.va_fileid) || !VATTR_IS(&va, va_parentid, parent) ||
        (expected && va.va_fileid != expected) || !VATTR_IS(&va, va_uid, 501) ||
        !VATTR_IS(&va, va_gid, 501) || !VATTR_IS_SUPPORTED(&va, va_mode) ||
        (va.va_mode & 07022) || (!directory && !VATTR_IS(&va, va_nlink, 1))) return ESTALE;
    if ((va.va_mode & 0700) != (directory ? 0700 : 0600)) return EACCES;
    if (!expected && (va.va_mode & 0777) != (directory ? 0755 : 0644)) return EACCES;
    *id = va.va_fileid;
    return 0;
}

static int
nx_air_create(vnode_t parent, const char *name, bool dir, vnode_t *out)
{
    vfs_context_t ctx = vfs_context_current();
    struct nameidata nd;
    struct vnode_attr va;
    NDINIT(&nd, CREATE, dir ? OP_MKDIR : OP_OPEN,
        USEDVP | LOCKPARENT | NOCROSSMOUNT | (dir ? WILLBEDIR : 0),
        UIO_SYSSPACE, CAST_USER_ADDR_T(name), ctx);
    nd.ni_dvp = parent;
    nd.ni_flag |= NAMEI_NOFOLLOW_ANY | NAMEI_RESOLVE_BENEATH;
    int error = namei(&nd);
    if (error) return error;
    vnode_t vp = nd.ni_vp;
    if (nd.ni_dvp != parent || vnode_mountedhere(parent) || vfs_isrdonly(vnode_mount(parent)))
        error = EXDEV;
    else if (vp) error = EEXIST;
    else {
        VATTR_INIT(&va);
        VATTR_SET(&va, va_type, dir ? VDIR : VREG);
        VATTR_SET(&va, va_mode, dir ? 0755 : 0644);
        VATTR_SET(&va, va_uid, 501);
        VATTR_SET(&va, va_gid, 501);
        va.va_vaflags |= VA_EXCLUSIVE;
        error = dir ? vn_authorize_mkdir(parent, &nd.ni_cnd, &va, ctx, NULL) :
                      vn_authorize_create(parent, &nd.ni_cnd, &va, ctx, NULL);
        if (!error) error = vn_create(parent, &vp, &nd, &va, 0, 0, NULL, ctx);
    }
    nameidone(&nd);
    if (nd.ni_dvp) vnode_put(nd.ni_dvp);
    if (!error && !vp) error = EIO;
    if (error && vp) vnode_put(vp);
    if (!error) *out = vp;
    return error;
}

static int
nx_air_directory(vnode_t dir, mount_t mp, uint64_t parent, const char *name,
    uint64_t expected, vnode_t *out, uint64_t *id)
{
    vnode_t child = NULLVP;
    int error = nx769j_ram_child(dir, name, true, &child);
    if (error == ENOENT && !expected) error = nx_air_create(dir, name, true, &child);
    if (!error) error = nx_air_identity(child, mp, parent, expected, true, id);
    if (!error) error = vnode_authorize(child, NULLVP, KAUTH_VNODE_SEARCH, vfs_context_current());
    if (error && child) vnode_put(child);
    if (!error) *out = child;
    return error;
}

static int
nx_air_publish(proc_t p, user_addr_t scratch, vnode_t dir, vnode_t file,
    const char *temp, const char *name)
{
    struct renameatx_np_args req = {.from = scratch + 0xc00, .to = scratch + 0xd00,
        .flags = RENAME_EXCL | RENAME_NOFOLLOW_ANY | RENAME_RESOLVE_BENEATH};
    int error = copyout(temp, req.from, strlen(temp) + 1);
    if (!error) error = copyout(name, req.to, strlen(name) + 1);
    if (error) return error;
    struct nameidata nd;
    struct vnode_attr va;
    int32_t fd, result = 0;
    vfs_context_t ctx = vfs_context_current();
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
        if (bound != dir) error = EXDEV;
        if (!error) error = nx_widget_expect(dir, temp, file);
        if (!error) error = nx_widget_expect(dir, name, NULLVP);
        if (!error) {
            req.fromfd = req.tofd = fd;
            error = renameatx_np(p, &req, &result);
            if (!error) error = nx_widget_expect(dir, name, file);
            if (!error) error = nx_widget_expect(dir, temp, NULLVP);
        }
        file_drop(fd);
    }
    int closed = close_nocancel(p, vfs_context_ucred(ctx), fd);
    return error ? error : closed;
}

static int
nx_air_install_one(proc_t p, user_addr_t scratch, vnode_t root, mount_t mp, vnode_t cache,
    const uint8_t *data, unsigned n, uint8_t *check)
{
    static const char hex[] = "0123456789abcdef";
    const char *temp = ".nx769j-air.tmp";
    char name[71];
    for (unsigned i = 0; i < 32; ++i) {
        name[2*i] = hex[data[64+i] >> 4];
        name[2*i+1] = hex[data[64+i] & 15];
    }
    memcpy(name + 64, ".nmir3", 7);
    const char first[] = {name[0], name[1], 0}, second[] = {name[2], name[3], 0};
    vnode_t high = NULLVP, low = NULLVP, file = NULLVP;
    vfs_context_t ctx = vfs_context_current();
    uint64_t a, b, id;
    int error = nx_widget_mount(root, mp);
    if (!error) error = nx_air_directory(cache, mp, 852, first, 0, &high, &a);
    if (!error) error = nx_air_directory(high, mp, a, second, 0, &low, &b);
    if (!error) error = nx_widget_expect(low, name, NULLVP);
    if (!error) error = nx_air_create(low, temp, false, &file);
    if (!error) error = nx_air_identity(file, mp, b, 0, false, &id);
    if (!error) error = vnode_authorize(file, NULLVP, KAUTH_VNODE_WRITE_DATA | KAUTH_VNODE_READ_DATA, ctx);
    if (!error) error = nx_widget_mount(root, mp);
    int resid = 0;
    if (!error) {
        error = vn_rdwr(UIO_WRITE, file, (caddr_t)data, (int)n, 0, UIO_SYSSPACE,
            0, vfs_context_ucred(ctx), &resid, p);
        if (!error && resid) error = EIO;
    }
    for (unsigned off = 0; !error && off < n; off += 4096) {
        unsigned count = MIN(n - off, 4096u);
        error = vn_rdwr(UIO_READ, file, (caddr_t)check, count, off, UIO_SYSSPACE,
            0, vfs_context_ucred(ctx), &resid, p);
        if (!error && (resid || memcmp(check, data + off, count))) error = EIO;
    }
    if (!error) error = nx_widget_mount(root, mp);
    if (!error) error = nx_air_publish(p, scratch, low, file, temp, name);
    if (file) vnode_put(file);
    if (low) vnode_put(low);
    if (high) vnode_put(high);
    return error;
}

static int
nx_air_install(proc_t p, user_addr_t scratch, vnode_t root, mount_t mp, unsigned *added)
{
    static const struct { const char *name; uint64_t id; } path[] = {
        {"mobile",53}, {"Library",54}, {"Caches",70}, {"com.apple.backboardd",851}, {"air-v3",852}
    };
    *added = 0;
    int error = nx_widget_mount(root, mp);
    if (error) return error;
    unsigned end = 0;
    const uint8_t *prev = NULL;
    for (unsigned i = 0; i < NX_AIR_SEED_COUNT; ++i) {
        const struct nx_air_seed *s = &nx_air_seeds[i];
        if (s->offset != end || s->length > sizeof(nx_air_seed_data) - end ||
            s->length <= NX_AIR_BINARY) return EINVAL;
        const uint8_t *blob = nx_air_seed_data + end;
        if ((prev && memcmp(prev, blob + 64, 32) >= 0) ||
            !nx_air_record(blob, s->length, blob + 64)) return EAUTH;
        prev = blob + 64;
        end += s->length;
    }
    if (end != sizeof(nx_air_seed_data)) return EINVAL;
    vnode_t current = root;
    uint64_t parent = 2;
    for (unsigned i = 0; !error && i < sizeof(path)/sizeof(path[0]); ++i) {
        vnode_t next = NULLVP;
        error = nx_air_directory(current, mp, parent, path[i].name, path[i].id, &next, &parent);
        if (current != root) vnode_put(current);
        current = next;
    }
    uint8_t *buf = NULL;
    if (!error && !(buf = kalloc_data(4096, Z_WAITOK))) error = ENOMEM;
    for (unsigned i = 0; !error && i < NX_AIR_SEED_COUNT; ++i) {
        const struct nx_air_seed *s = &nx_air_seeds[i];
        error = nx_air_install_one(p, scratch, root, mp, current, nx_air_seed_data + s->offset,
            s->length, buf);
        if (!error) ++*added;
    }
    if (buf) kfree_data(buf, 4096);
    if (current && current != root) vnode_put(current);
    return error;
}
