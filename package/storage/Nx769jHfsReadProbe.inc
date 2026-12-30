// SPDX-License-Identifier: BSD-2-Clause-Patent
// Optional one-shot readback on the validated shadow mount. No path lookup,
// file creation, attribute changes, conversion or persistent output.
#include <libkern/crypto/sha2.h>

struct nx_bv4_expect {
    uint32_t fileid, type, length;
    uint8_t digest[SHA256_DIGEST_LENGTH];
};

static const struct nx_bv4_expect nx_bv4_samples[] = {
#include "Nx769jBv4Samples.inc"
};
_Static_assert(sizeof(nx_bv4_samples) / sizeof(nx_bv4_samples[0]) == 2, "one sample per type");

static int
nx_bv4_test_file(mount_t mp, const struct nx_bv4_expect *item, uint32_t *bytes)
{
    vfs_context_t ctx = vfs_context_current();
    vnode_t vp = NULLVP;
    *bytes = 0;
    int error = VFS_VGET(mp, item->fileid, &vp, ctx);
    if (error) return error;
    if (!vp) return EIO;
    if (!nx_bv4_volume(vp) || vnode_mount(vp) != mp ||
        nx769j_hfs_bv4_fileid(vp) != item->fileid) {
        vnode_put(vp);
        return EINVAL;
    }

    struct vnode_attr va;
    VATTR_INIT(&va);
    VATTR_WANTED(&va, va_flags);
    VATTR_WANTED(&va, va_data_size);
    error = vnode_getattr(vp, &va, ctx);
    if (!error && (!VATTR_IS_SUPPORTED(&va, va_flags) || !(va.va_flags & UF_COMPRESSED) ||
        !VATTR_IS(&va, va_data_size, item->length))) error = EINVAL;
    if (!error) error = VNOP_OPEN(vp, FREAD, ctx);
    if (error) {
        vnode_put(vp);
        return error;
    }
    const unsigned chunk = 65536;
    uint8_t *buf = kalloc_data(chunk, Z_WAITOK);
    if (!buf) {
        error = ENOMEM;
    } else {
        uint8_t digest[SHA256_DIGEST_LENGTH];
        SHA256_CTX hash;
        SHA256_Init(&hash);
        while (*bytes < item->length) {
            int n = (int)MIN(item->length - *bytes, chunk), resid = 0;
            error = vn_rdwr(UIO_READ, vp, (caddr_t)buf, n, *bytes, UIO_SYSSPACE,
                0, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
            if (!error && resid) error = EIO;
            if (error) break;
            SHA256_Update(&hash, buf, (unsigned)n);
            *bytes += (unsigned)n;
        }
        SHA256_Final(digest, &hash);
        if (!error && memcmp(digest, item->digest, sizeof(digest))) error = EIO;
        if (!error) {
            int resid = 0;
            error = vn_rdwr(UIO_READ, vp, (caddr_t)buf, 1, (off_t)item->length + 1, UIO_SYSSPACE,
                0, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
            if (!error && resid != 1) error = EIO;
        }
        kfree_data(buf, chunk);
    }
    int close_error = VNOP_CLOSE(vp, FREAD, ctx);
    vnode_put(vp);
    return error ? error : close_error;
}

static void
nx_bv4_probe(mount_t mp)
{
    for (unsigned i = 0; i < 2; ++i) {
        const struct nx_bv4_expect *item = &nx_bv4_samples[i];
        uint32_t count = 0;
        int error = nx_bv4_test_file(mp, item, &count);
        printf("NX769J HFSX readcheck ino=%u expected_type=%u bytes=%u matched=%u err=%d\n",
            item->fileid, item->type, count, (unsigned)!error, error);
    }
}
