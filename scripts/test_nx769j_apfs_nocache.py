"""Exercise the staged resident APFS read dispatch and direct transfer loop.

Pass --volume-check OS.dmg dyld_shared_cache_arm64e.01 on Linux to compare
the 24A446 SystemOS file against an independently extracted reference.
"""
import hashlib
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import sys
import tempfile
import unittest

links = runpy.run_path(str(Path(__file__).with_name('test_nx769j_apfs_links.py')))

STUBS = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>

#ifdef SYSTEM_VOLUME
#include <sys/stat.h>
#include <unistd.h>
#include <fcntl.h>
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wsign-compare"
#include "apfs_lib.c"
#pragma GCC diagnostic pop
static uint8_t reference[APFS_IOBUF_DEFAULT];
static int reference_fd;
#else
struct apfs_inode { uint64_t size; };
struct apfs_vol { int unused; };
struct apfs_cfile { int unused; };
#endif

#if defined(_WIN32)
typedef char *caddr_t;
#endif
typedef int64_t user_ssize_t;
enum uio_seg { UIO_USERSPACE=0, UIO_SYSSPACE=2, UIO_PHYS_SYSSPACE=4,
               UIO_USERSPACE32=5, UIO_USERSPACE64=8, UIO_PHYS_USERSPACE64=10 };
struct uio { int64_t offset, resid; enum uio_seg uio_segflg; };
typedef struct uio *uio_t;
#define uio_offset(u) ((u)->offset)
#define uio_resid(u) ((u)->resid)
#define uio_isuserspace(u) ((u)->uio_segflg == UIO_USERSPACE || \
    (u)->uio_segflg == UIO_USERSPACE32 || (u)->uio_segflg == UIO_USERSPACE64)
#define IO_NOCACHE 0x0800
#define IO_NOCACHE_SYSSPACE 0x1000000
#define MIN(a,b) ((a)<(b)?(a):(b))
#define os_atomic_inc(p,o) (++*(p))
#define os_atomic_dec(p,o) (--*(p))
#define os_atomic_add(p,v,o) (*(p)+=(v))
#define os_atomic_store(p,v,o) (*(p)=(v))
#define os_atomic_load(p,o) (*(p))
static int pid = 1;
static int proc_selfpid(void) { return pid; }
struct apfs_lock_proc { uint64_t read_calls, read_bytes, read_ticks; };
struct apfs_mount {
    struct { int requests; } am_nx;
    struct apfs_lock_proc proc;
    struct apfs_vol am_vol;
    int am_ubc_read;
    size_t am_iobuf_size;
    uint64_t am_read_bytes, am_read_calls, am_read_ticks, am_read_cached, am_read_filled;
};
struct vnode {
    struct apfs_mount *mount;
    struct apfs_inode an_ino;
    uint64_t an_size, an_read_next;
    struct apfs_cfile an_cf;
    int ubc, kind;
};
typedef struct vnode *vnode_t;
struct vnop_read_args { vnode_t a_vp; uio_t a_uio; int a_ioflag; };
#define APFS_VP_MOUNT(v) ((v)->mount)
#define APFS_VP(v) (v)
#define UBCINFOEXISTS(v) ((v)->ubc)
#define vnode_isdir(v) ((v)->kind == 1)
#define vnode_isreg(v) ((v)->kind == 0)
#define lock_proc(am) (&(am)->proc)
#define apfs_ticks() 1

static uint8_t buf[APFS_IOBUF_DEFAULT];
static struct {
    int cached, gets, puts, locks, unlocks, rounds, moves;
    bool allow_pair;
    size_t wants[32];
    int read_error, copy_error, no_buffer, zero_read;
    struct apfs_mount *arriving_reader;
    size_t short_read;
} trace;
static void apfs_lock(struct apfs_mount *am) {
    assert(trace.locks == trace.unlocks && am->am_nx.requests > 0);
    trace.locks++;
}
static void apfs_unlock(struct apfs_mount *am) {
    assert(trace.locks == trace.unlocks + 1);
    trace.unlocks++;
}
static uint8_t *apfs_iobuf_get(struct apfs_mount *am) {
    trace.gets++;
    return trace.no_buffer ? NULL : buf;
}
static void apfs_iobuf_put(struct apfs_mount *am, uint8_t *data) {
    assert(data == buf && trace.locks == trace.unlocks);
    trace.puts++;
}
#ifndef SYSTEM_VOLUME
static int apfs_read_file_io(struct apfs_vol *vol, struct apfs_inode *ino, struct apfs_cfile *cf, uint64_t pos,
                          uint8_t *data, size_t want, size_t *got, bool boot_pair) {
    assert(boot_pair == (want == APFS_IOBUF_DEFAULT && trace.allow_pair));
    assert(data == buf && pos < ino->size && want <= sizeof(buf));
    assert(trace.locks == trace.unlocks + 1 && trace.rounds < 32);
    trace.wants[trace.rounds++] = want;
    if (trace.rounds == trace.read_error) return EIO;
    if (trace.rounds == trace.zero_read) { *got=0; return 0; }
    *got = MIN(want, ino->size - pos);
    if (trace.short_read && trace.rounds == 1) *got=MIN(trace.short_read, *got);
    for (size_t i=0; i<*got; i++) data[i]=(uint8_t)(pos+i);
    return 0;
}
#endif
static int uiomove(caddr_t data, int count, uio_t u) {
    assert(trace.locks == trace.unlocks && count > 0 && count <= u->resid);
    if (++trace.moves == trace.copy_error) return EFAULT;
#ifdef SYSTEM_VOLUME
    assert((size_t)count <= sizeof(reference));
    assert(pread(reference_fd, reference, count, u->offset) == count);
    assert(!memcmp(data, reference, count));
#else
    for (int i=0; i<count; i++) assert((uint8_t)data[i] == (uint8_t)(u->offset+i));
#endif
    u->offset += count;
    u->resid -= count;
    /* A second request can start while this caller has dropped am_lock. */
    if (trace.moves == 1 && trace.arriving_reader)
        trace.arriving_reader->am_nx.requests++;
    return 0;
}
static int apfs_read_cached(struct apfs_mount *am, vnode_t vp, uio_t u,
                            struct apfs_inode *ino, uint64_t size,
                            uint64_t *cached, uint64_t *filled) {
    trace.cached++;
    *cached = MIN((uint64_t)u->resid, size-(uint64_t)u->offset);
    u->offset += *cached;
    u->resid -= *cached;
    return 0;
}
"""

CASES = r"""
enum { SHARED=128*1024, ALONE=1024*1024 };
_Static_assert(APFS_IOBUF_DEFAULT == ALONE && APFS_ROUND_SHARED == SHARED,
               "Check the reference round sizes");
struct scenario {
    const char *name;
    int flags;
    enum uio_seg seg;
    bool cached, non_pid1;
    int no_ubc, disabled, kind, other_reader, arriving_reader;
    int read_error, copy_error, no_buffer, zero_read;
    size_t short_read;
    int64_t offset, length, size, transferred;
    int error, rounds, moves;
    size_t wants[10];
};
static int failures;
static void run(struct scenario s) {
    memset(&trace, 0, sizeof(trace));
    struct apfs_mount am = {.am_ubc_read=!s.disabled, .am_iobuf_size=APFS_IOBUF_DEFAULT};
    am.am_nx.requests = s.other_reader;
    trace.arriving_reader = s.arriving_reader ? &am : NULL;
    pid = s.non_pid1 ? 2 : 1;
    trace.allow_pair = !s.non_pid1 && (s.flags & IO_NOCACHE) && s.seg == UIO_SYSSPACE &&
        !s.other_reader;
    trace.read_error = s.read_error;
    trace.copy_error = s.copy_error;
    trace.no_buffer = s.no_buffer;
    trace.short_read = s.short_read;
    trace.zero_read = s.zero_read;
    struct vnode vp = {.mount=&am, .ubc=!s.no_ubc, .kind=s.kind, .an_size=s.size,
                       .an_ino={s.size}, .an_read_next=UINT64_MAX};
    struct uio u = {s.offset, s.length, s.seg};
    /* XNU's uio_isuserspace also returns false for physical segments. */
    if (s.seg == UIO_PHYS_USERSPACE64 || s.seg == UIO_PHYS_SYSSPACE || s.seg == UIO_SYSSPACE)
        assert(!uio_isuserspace(&u));
    struct vnop_read_args ap = {&vp, &u, s.flags};
    int rc = apfs_vnop_read(&ap);
    int before = failures;
#define CHECK(cond) do { if (!(cond)) { \
    fprintf(stderr, "FAIL %s %s (rc=%d cached=%d rounds=%d uiomove=%d)\n", \
            s.name, #cond, rc, trace.cached, trace.rounds, trace.moves); \
    failures++; \
} } while (0)
    CHECK(rc == s.error);
    CHECK(trace.cached == s.cached);
    CHECK(trace.rounds == s.rounds && trace.moves == s.moves);
    CHECK(trace.gets == (s.rounds > 0 || s.no_buffer) && trace.puts == (s.rounds > 0));
    CHECK(trace.locks == s.rounds && trace.unlocks == trace.locks);
    CHECK(am.am_nx.requests == s.other_reader + s.arriving_reader);
    CHECK(u.offset == s.offset + s.transferred && u.resid == s.length - s.transferred);
    CHECK(am.am_read_bytes == (uint64_t)s.transferred);
    CHECK(am.am_read_cached == (s.cached ? (uint64_t)s.transferred : 0));
    CHECK(vp.an_read_next == (s.cached ? (uint64_t)u.offset : UINT64_MAX));
    for (int i=0; i<s.rounds; i++) CHECK(trace.wants[i] == s.wants[i]);
    if (before == failures) printf("PASS %s\n", s.name);
#undef CHECK
}
static void check(const char *name, int flags, enum uio_seg seg, bool direct) {
    run((struct scenario){.name=name, .flags=flags, .seg=seg, .cached=!direct,
        .offset=13, .length=199, .size=512, .transferred=199,
        .rounds=direct, .moves=direct, .wants={199}});
}
int main(void) {
    check("system-nocache", IO_NOCACHE, UIO_SYSSPACE, true);
    check("system-other-flags", IO_NOCACHE|1, UIO_SYSSPACE, true);
    check("system-default", 0, UIO_SYSSPACE, false);
    check("system-without-nocache", IO_NOCACHE_SYSSPACE, UIO_SYSSPACE, false);
    check("user-default", 0, UIO_USERSPACE64, false);
    check("user32-nocache", IO_NOCACHE, UIO_USERSPACE32, false);
    check("user64-nocache", IO_NOCACHE, UIO_USERSPACE64, false);
    check("physical-system", IO_NOCACHE, UIO_PHYS_SYSSPACE, false);
    check("physical-user", IO_NOCACHE, UIO_PHYS_USERSPACE64, false);
    const struct scenario cases[] = {
        {"no-ubc", 0, UIO_USERSPACE64, .no_ubc=1, .length=19, .size=19,
            .transferred=19, .rounds=1, .moves=1, .wants={19}},
        {"ubc-disabled", 0, UIO_SYSSPACE, .disabled=1, .length=19, .size=19,
            .transferred=19, .rounds=1, .moves=1, .wants={19}},
        {"directory", IO_NOCACHE, UIO_SYSSPACE, .kind=1, .length=1, .size=1, .error=EISDIR},
        {"special", IO_NOCACHE, UIO_SYSSPACE, .kind=2, .length=1, .size=1, .error=EINVAL},
        {"negative", IO_NOCACHE, UIO_SYSSPACE, .offset=-1, .length=1, .size=1, .error=EINVAL},
        {"empty", IO_NOCACHE, UIO_SYSSPACE, .size=13},
        {"eof", IO_NOCACHE, UIO_SYSSPACE, .offset=13, .length=199, .size=13},
        {"past-eof", IO_NOCACHE, UIO_SYSSPACE, .offset=14, .length=199, .size=13},
        {"partial-eof", IO_NOCACHE, UIO_SYSSPACE, .offset=13, .length=199, .size=113,
            .transferred=100, .rounds=1, .moves=1, .wants={199}},
        {"short-retry", IO_NOCACHE, UIO_SYSSPACE, .short_read=7, .offset=5, .length=32,
            .size=48, .transferred=32, .rounds=2, .moves=2, .wants={32,25}},
        {"zero-progress", IO_NOCACHE, UIO_SYSSPACE, .zero_read=2, .short_read=7,
            .length=32, .size=32, .transferred=7, .rounds=2, .moves=1, .wants={32,25}},
        {"no-buffer", IO_NOCACHE, UIO_SYSSPACE, .no_buffer=1, .length=32, .size=32,
            .error=ENOMEM},
        {"read-error", IO_NOCACHE, UIO_SYSSPACE, .read_error=2, .short_read=7,
            .length=32, .size=32, .transferred=7, .error=EIO, .rounds=2, .moves=1,
            .wants={32,25}},
        {"uiomove-error", IO_NOCACHE, UIO_SYSSPACE, .copy_error=2, .short_read=7,
            .length=32, .size=32, .transferred=7, .error=EFAULT, .rounds=2, .moves=2,
            .wants={32,25}},
        {"exclusive-1MiB", IO_NOCACHE, UIO_SYSSPACE, .length=ALONE+17, .size=ALONE+17,
            .transferred=ALONE+17, .rounds=2, .moves=2, .wants={ALONE,17}},
        {"non-pid1-1MiB", IO_NOCACHE, UIO_SYSSPACE, .non_pid1=true, .length=ALONE,
            .size=ALONE, .transferred=ALONE, .rounds=1, .moves=1, .wants={ALONE}},
        {"ordinary-1MiB", 0, UIO_SYSSPACE, .disabled=1, .length=ALONE,
            .size=ALONE, .transferred=ALONE, .rounds=1, .moves=1, .wants={ALONE}},
        {"user-1MiB", IO_NOCACHE, UIO_USERSPACE64, .no_ubc=1, .length=ALONE,
            .size=ALONE, .transferred=ALONE, .rounds=1, .moves=1, .wants={ALONE}},
        {"contended-128KiB", IO_NOCACHE, UIO_SYSSPACE, .other_reader=1, .length=ALONE+17,
            .size=ALONE+17, .transferred=ALONE+17, .rounds=9, .moves=9,
            .wants={SHARED,SHARED,SHARED,SHARED,SHARED,SHARED,SHARED,SHARED,17}},
        {"contention-after-uiomove", IO_NOCACHE, UIO_SYSSPACE, .arriving_reader=1,
            .length=ALONE+SHARED+17, .size=ALONE+SHARED+17, .transferred=ALONE+SHARED+17,
            .rounds=3, .moves=3, .wants={ALONE,SHARED,17}},
    };
    for (size_t i=0; i<sizeof(cases)/sizeof(cases[0]); i++) run(cases[i]);
    return failures != 0;
}
"""


VOLUME = r"""
static int disk(void *ctx, uint64_t off, void *data, size_t len) {
    return pread(*(int *)ctx, data, len, off) == (ssize_t)len ? 0 : EIO;
}
static int open_file(const char *path, struct stat *st) {
    int fd=open(path, O_RDONLY|O_NOFOLLOW);
    assert(fd>=0 && !fstat(fd, st) && S_ISREG(st->st_mode));
    return fd;
}
int main(int argc, char **argv) {
    assert(argc==3);
    struct stat st;
    int fd=open_file(argv[1], &st);
    struct apfs_dev dev={&fd,st.st_size,disk,disk,NULL};
    struct apfs_nx nx;
    struct apfs_mount am={.am_ubc_read=1, .am_iobuf_size=APFS_IOBUF_DEFAULT};
    struct vnode vp={.mount=&am, .ubc=1};
    uint64_t id;
    uint8_t type;
    const char *path="/System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64e.01";
    assert(!apfs_nx_open(&nx, &dev) && !apfs_vol_open(&nx, 0, &am.am_vol));
    assert(!apfs_path_lookup(&am.am_vol, path, &id, &type));
    assert(!apfs_inode_get(&am.am_vol, id, &vp.an_ino));
    assert(!apfs_inode_size(&am.am_vol, &vp.an_ino, &vp.an_size));
    reference_fd=open_file(argv[2], &st);
    assert(vp.an_size == (uint64_t)st.st_size);
    /* The fixture is the 24A446 iPhone17,2 .01 subcache. Its signature
       starts after 8013 16 KiB blocks. Compare the signature separately. */
    const int64_t limit=8013*16384, chunk=1024*1024;
    assert(st.st_size == limit+262144);
    for (int readers=1; readers<=2; readers++) {
        memset(&trace, 0, sizeof(trace));
        am.am_nx.requests=readers-1;
        int calls=0;
        for (int64_t pos=0; pos<st.st_size;) {
            int64_t len=pos<limit ? MIN(chunk,limit-pos) : st.st_size-limit;
            struct uio u={pos,len,UIO_SYSSPACE};
            struct vnop_read_args ap={&vp,&u,IO_NOCACHE};
            assert(!apfs_vnop_read(&ap) && !u.resid && u.offset==pos+len);
            assert(!trace.cached && trace.locks==trace.unlocks && trace.moves==trace.locks);
            assert(am.am_nx.requests==readers-1);
            calls++;
            pos+=len;
        }
        assert(trace.gets==calls && trace.puts==calls && calls==127);
        assert(trace.moves==(readers==1 ? 127 : 1004));
        assert(!am.am_read_cached && am.am_read_bytes==vp.an_size*readers);
        printf("PASS readers=%d bytes=%lld calls=%d moves=%d cached=%d\n",
               readers,(long long)st.st_size,calls,trace.moves,trace.cached);
    }
    apfs_cfile_fini(&vp.an_cf);
    apfs_nx_close(&nx);
    close(reference_fd);
    close(fd);
}
"""


def exercise(*files):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        dest = links['stage'](root)
        header = (dest/'apfs.h').read_text()
        ops = (dest/'apfs_vnops.c').read_text()
        constants = links['section'](header, '#define APFS_IOBUF_DEFAULT', '#define APFS_IOBUF_KEEP')
        reads = links['section'](ops, 'static int\napfs_read_direct(', 'static int\napfs_vnop_pagein(')
        print('APFS', links['BUILD']['REV'], 'read SHA-256',
              hashlib.sha256(reads.encode()).hexdigest(), flush=True)
        source = dest/'read.c'
        source.write_text(constants + STUBS + reads + (VOLUME if files else CASES))
        binary = root/'read.exe'
        flags = (['-DSYSTEM_VOLUME', dest/'apfs_zbitmap.c', '-ffunction-sections', '-fdata-sections',
                  '-Wl,--gc-sections', '-l:libdeflate.so.0', '-lz', '-lcrypto'] if files else [])
        subprocess.run([links['CC'], '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-Wno-unused-parameter', *shlex.split(os.getenv('CFLAGS', '')),
                        '-UNDEBUG', source, *flags, '-o', binary], check=True)
        subprocess.run([binary, *files], check=True, timeout=120 if files else 15)


@unittest.skipUnless(links['CC'], 'C compiler required')
class NoCache(unittest.TestCase):
    def test_read(self):
        exercise()


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--volume-check':
        volume, reference = map(Path, sys.argv[2:])
        if any(not p.is_file() or p.is_symlink() for p in (volume, reference)):
            raise ValueError('supply regular unmounted SystemOS and subcache files')
        with reference.open('rb') as f:
            digest = hashlib.file_digest(f, 'sha256').hexdigest()
        if digest != '50f8a3a098ebc097ac729ee85e9199fcbf3419b8e9e4cfa6f256f4c6b5848074':
            raise ValueError('expected 24A446 dyld_shared_cache_arm64e.01')
        print('Reference SHA-256', digest, flush=True)
        exercise(volume, reference)
    else:
        unittest.main()
