// SPDX-License-Identifier: BSD-2-Clause-Patent
// The NX769J Data samples contain one complete bv41 stream per piece.
// Reject other encodings instead of guessing the data layout.
enum { NX_BV4_PIECE = 65536, NX_BV4_MAX = 128 << 20, NX_BV4_SLOTS = NX_BV4_MAX / NX_BV4_PIECE + 1 };

struct nx_bv4_source {
    int (*read)(void *cookie, uint32_t offset, void *out, uint32_t n);
    void *cookie;
    size_t bytes;
};

struct nx_bv4_work {
    uint32_t offset[NX_BV4_SLOTS];
    uint8_t input[NX_BV4_PIECE + 1];
    uint8_t output[NX_BV4_PIECE + 1];
};

static uint32_t
nx_bv4_le(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static int
nx_bv4_decode(const uint8_t *src, size_t bytes, size_t expected, uint8_t *dst)
{
    if (!src || !dst || !expected || expected > NX_BV4_PIECE ||
        bytes <= 16 || bytes > NX_BV4_PIECE + 1) return EIO;
    if (memcmp(src, "bv41", 4)) return ENOTSUP;
    if (nx_bv4_le(src + 4) != expected || nx_bv4_le(src + 8) != bytes - 16 ||
        memcmp(src + bytes - 4, "bv4$", 4)) return EIO;
    // lz4raw_decode_buffer can report a full destination on truncated output.
    size_t produced = lz4raw_decode_buffer(dst, expected + 1, src + 12, bytes - 16, NULL);
    return produced == expected ? 0 : EIO;
}

static int
nx_bv4_plan(const struct nx_bv4_source *src, uint64_t size, struct nx_bv4_work *work)
{
    if (!size || size > NX_BV4_MAX || !work || !src || !src->read) return EINVAL;
    uint32_t count = (uint32_t)((size + NX_BV4_PIECE - 1) / NX_BV4_PIECE);
    uint32_t table = 4u * (count + 1u);
    if (src->bytes <= table || src->bytes > table + (uint64_t)count * (NX_BV4_PIECE + 1)) return EIO;
    int error = src->read(src->cookie, 0, work->offset, table);
    if (error) return error;
    for (uint32_t i = 0; i <= count; ++i) {
        uint32_t at = nx_bv4_le((const uint8_t *)&work->offset[i]);
        if (i == 0 && at != table) return EIO;
        if (i && (at <= work->offset[i-1] || at - work->offset[i-1] > NX_BV4_PIECE + 1 ||
                  at - work->offset[i-1] <= 16)) return EIO;
        if (at > src->bytes) return EIO;
        work->offset[i] = at;
    }
    return work->offset[count] == src->bytes ? 0 : EIO;
}

static int
nx_bv4_fetch(uint32_t kind, const uint8_t *attr, size_t extra, uint64_t size,
    const struct nx_bv4_source *src, off_t offset, user_ssize_t length, int nvec,
    decmpfs_vector *vec, uint64_t *done, struct nx_bv4_work *work)
{
    if (!done) return EINVAL;
    *done = 0;
    if (kind != 15 && kind != 16) return ENOTSUP;
    if (!work || size == 0 || size > NX_BV4_MAX || offset < 0 || length < 0 ||
        nvec <= 0 || nvec > 64 || !vec) return EINVAL;
    if (kind == 15 && (!attr || !extra || size > NX_BV4_PIECE || extra > 3802-16 || src)) return EIO;
    if (kind == 16 && (extra || !src)) return EIO;
    if ((uint64_t)offset >= size || length == 0) return 0;
    uint64_t want = (uint64_t)length < size - (uint64_t)offset ? (uint64_t)length : size - (uint64_t)offset;
    uint64_t needed = want;
    for (int i = 0; i < nvec; ++i) {
        if (vec[i].size < 0 || (vec[i].size && !vec[i].buf)) return EINVAL;
        needed -= needed < (uint64_t)vec[i].size ? needed : (uint64_t)vec[i].size;
    }
    if (needed) return EINVAL;
    if (kind == 16) {
        int error = nx_bv4_plan(src, size, work);
        if (error) return error;
    }
    int v = 0;
    size_t pos = 0;
    uint64_t taken = 0;
    while (taken < want) {
        uint64_t at = (uint64_t)offset + taken;
        uint32_t index = (uint32_t)(at / NX_BV4_PIECE);
        uint32_t skip = (uint32_t)(at % NX_BV4_PIECE);
        uint64_t left = size - (uint64_t)index * NX_BV4_PIECE;
        size_t logical = left > NX_BV4_PIECE ? NX_BV4_PIECE : (size_t)left;
        const uint8_t *frame = attr;
        size_t bytes = extra;
        if (kind == 16) {
            uint32_t base = work->offset[index];
            uint32_t span = work->offset[index+1] - base;
            int error = src->read(src->cookie, base, work->input, span);
            if (error) return error;
            frame = work->input;
            bytes = span;
        }
        int err = nx_bv4_decode(frame, bytes, logical, work->output);
        if (err) return err;
        size_t block = logical - skip;
        if (block > want - taken) block = (size_t)(want - taken);
        while (block > 0) {
            if (v >= nvec) return EIO;
            size_t n = (size_t)vec[v].size - pos;
            if (!n) { ++v; pos = 0; continue; }
            if (n > block) n = block;
            memcpy((uint8_t *)vec[v].buf + pos, work->output + skip, n);
            taken += n;
            pos += n;
            skip += (uint32_t)n;
            block -= n;
        }
    }
    *done = taken;
    return 0;
}
