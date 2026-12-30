"""Test two- and four-way boot reads against the staged APFS implementation."""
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
#if !defined(_WIN32)
#include <pthread.h>
#endif
enum { PAGE=4096, HALF=512*1024, SIZE=2*HALF };
enum layout { PLAIN, SPLIT, HOLE, ZERO, BROKEN, EMPTY, WRAP };
enum dispatch { FORWARD, REVERSE, FAILED, INCOMPLETE, CONCURRENT, BAD_ITEM, BAD_WORKER };
typedef int (*item_fn)(void *, uint32_t, uint32_t);
typedef int (*read_fn)(void *, uint64_t, void *, size_t);
struct apfs_nx {
    struct { void *ctx; read_fn read_data, read; uint64_t size; } dev;
    uint64_t block_count;
    uint32_t block_size, parallel_max, requests;
    int (*parallel)(void *, uint32_t, uint32_t, item_fn, void *);
    void *parallel_ctx;
    uint64_t data_calls, data_bytes, data_ticks;
};
struct apfs_vol {struct apfs_nx *nx;};
struct apfs_scratch {uint8_t raw[2*PAGE];};
static struct apfs_scratch scratch;
static uint8_t media[SIZE+2*PAGE], output[SIZE+2];
static struct {
    bool held, borrowed, no_scratch;
    int error[4], jobs, unlocks;
    unsigned items, seen[4], checked[4], bad_block;
    enum layout layout;
    enum dispatch dispatch;
} state;
static struct apfs_scratch *scratch_get(struct apfs_nx *nx) {
    assert(state.held && !state.borrowed);
    if (state.no_scratch) return NULL;
    state.borrowed = true;
    return &scratch;
}
static void scratch_put(struct apfs_nx *nx, struct apfs_scratch *sc) {
    assert(sc == &scratch && state.held && state.borrowed);
    state.borrowed = false;
}
static void nx_unlock(struct apfs_nx *nx) {
    assert(state.held && state.borrowed);
    state.held = false;
    state.unlocks++;
}
static void nx_relock(struct apfs_nx *nx) {
    assert(!state.held && state.borrowed);
    state.held = true;
}
static uint64_t apfs_ticks(void) { return 1; }

static int read_data(void *ctx, uint64_t off, void *dst, size_t len) {
    assert(!state.held && state.borrowed && off <= sizeof(media) && len <= sizeof(media)-off);
    assert(off % PAGE == 0 && len % PAGE == 0);
    unsigned item = 0;
    if (state.jobs) {
        assert(len == SIZE/state.items && off >= PAGE && (off-PAGE)%len == 0);
        item = (off-PAGE)/len;
        assert(item < state.items && !state.seen[item]++);
        assert(dst == output+1+off-PAGE);
    }
    if (state.error[item]) return state.error[item];
    /* Model the verified callback. Never retry failed pages via dev.read. */
    for (size_t i=0; i<len; i+=PAGE) {
        if (state.bad_block == (off+i)/PAGE) return EIO;
        ++state.checked[item];
    }
    memcpy(dst, media+off, len);
    return 0;
}
static int metadata_read(void *ctx, uint64_t off, void *dst, size_t len) {
    assert(!state.jobs);
    return read_data(ctx,off,dst,len);
}
#if !defined(_WIN32)
struct work { item_fn fn; void *arg; unsigned item; };
static void *helper(void *arg) {
    const struct work *w=arg;
    assert(!w->fn(w->arg, w->item, w->item));
    return NULL;
}
#endif
static int dispatch(void *ctx, uint32_t n, uint32_t workers, item_fn fn, void *arg) {
    assert(!state.held && state.borrowed && n == state.items && workers == n);
    state.jobs++;
    if (state.dispatch == FAILED) return ENOMEM;
    if (state.dispatch == BAD_ITEM) return fn(arg, n, 1);
    if (state.dispatch == BAD_WORKER) return fn(arg, 0, n);
#if !defined(_WIN32)
    if (state.dispatch == CONCURRENT) {
        pthread_t threads[4];
        struct work w[4];
        for (unsigned i=1; i<n; ++i) {
            w[i] = (struct work){fn, arg, i};
            assert(!pthread_create(&threads[i], NULL, helper, &w[i]));
        }
        assert(!fn(arg, 0, 0));
        for (unsigned i=1; i<n; ++i) assert(!pthread_join(threads[i], NULL));
        return 0;
    }
#endif
    for (unsigned i=0; i<n; ++i) {
        if (state.dispatch == INCOMPLETE && i == n-1) continue;
        assert(!fn(arg, state.dispatch == REVERSE ? n-1-i : i, 0));
    }
    return 0;
}
"""

PLAN = r"""
static int stream_plan(struct apfs_vol *vol, uint64_t id, uint64_t off, uint64_t len,
    struct apfs_run *r, uint32_t max, uint32_t *n, uint64_t *covered) {
    assert(state.held && state.borrowed && max >= 2 && len <= SIZE);
    uint32_t bs = vol->nx->block_size;
    *n = 1;
    *covered = len;
    r[0] = (struct apfs_run){.addr=1, .skew=off % bs, .len=len};
    switch (state.layout) {
    case SPLIT:
        *n = 2;
        r[0].len = HALF;
        r[1] = (struct apfs_run){.at=HALF, .addr=1+HALF/bs, .len=HALF};
        break;
    case HOLE: r[0].len -= PAGE; break;
    case ZERO: *n = 0; break;
    case BROKEN: return EINVAL;
    case EMPTY: *covered = 0; break;
    case WRAP: r[0].addr = UINT64_MAX / PAGE + 2; break;
    default: break;
    }
    return 0;
}
"""

CASES = r"""
struct scenario {
    const char *name;
    enum layout layout;
    enum dispatch dispatch;
    int first, second, third, fourth, expected, jobs;
    uint64_t offset;
    size_t short_by;
    bool no_pool, no_helper, no_data, no_scratch, unselected, larger_blocks;
    uint64_t device_bytes, blocks;
    bool unknown_size, no_io;
    unsigned max_threads, bad_block;
    bool joined_reader;
};
static void check(struct scenario s) {
    fprintf(stderr,"CASE %s\n",s.name);
    memset(&state, 0, sizeof(state));
    memset(output, 0x5a, sizeof(output));
    state.held = true;
    state.layout = s.layout;
    state.dispatch = s.dispatch;
    state.error[0] = s.first;
    state.error[1] = s.second;
    state.error[2] = s.third;
    state.error[3] = s.fourth;
    state.bad_block = s.bad_block;
    state.items = s.joined_reader || (s.max_threads && s.max_threads < 4) ? 2 : EXPECTED_SLICES;
    state.no_scratch = s.no_scratch;
    struct apfs_nx nx = {
        .dev={NULL, s.no_data ? NULL : read_data, metadata_read,
              s.unknown_size ? 0 : (s.device_bytes ? s.device_bytes : sizeof(media))},
        .block_count=s.blocks ? s.blocks : sizeof(media)/PAGE,
        .block_size=s.larger_blocks ? 2*PAGE : PAGE,
        .parallel_max=s.no_helper ? 1 : (s.max_threads ? s.max_threads : 6),
        .requests=s.joined_reader ? 2 : 1,
        .parallel=s.no_pool ? NULL : dispatch,
    };
    struct apfs_vol vol = {&nx};
    size_t got=(size_t)-1;
    int rc=read_plain(&vol, 17, s.offset+SIZE-s.short_by, s.offset,
                      output+1, SIZE, &got, !s.unselected);
    assert(rc == s.expected && got == (rc ? 0 : SIZE-s.short_by));
    assert(state.held && !state.borrowed && state.jobs == s.jobs);
    assert(output[0] == 0x5a && output[SIZE+1] == 0x5a);
    if (s.no_io) {
        assert(!nx.data_calls && !nx.data_bytes);
        for (size_t i=0; i<SIZE; ++i) assert(output[i+1]==0x5a);
    } else if (s.jobs) {
        unsigned expected = s.dispatch==FAILED ? 0 : state.items-(s.dispatch==INCOMPLETE);
        assert(nx.data_calls == expected && nx.data_bytes == SIZE/state.items*expected && state.unlocks == 1);
        for (unsigned i=0; i<state.items; ++i) {
            assert(state.seen[i] == (i<expected));
            if (!rc) assert(state.checked[i] == SIZE/PAGE/state.items);
        }
    }
    if (!rc) {
        size_t n=s.layout == ZERO ? 0 : s.layout == HOLE ? SIZE-PAGE : got;
        assert(!memcmp(output+1, media+nx.block_size+s.offset, n));
        for (size_t i=n; i<got; i++) assert(!output[i+1]);
        for (size_t i=got; i<SIZE; i++) assert(output[i+1] == 0x5a);
    }
    printf("PASS %s\n", s.name);
}
int main(void) {
    for (size_t i=0; i<sizeof(media); i++) media[i]=(uint8_t)(i*37 + (i>>12)*19 + (i>>17));
    const struct scenario tests[] = {
        {"owner-only", .jobs=1},
        {"reverse", .dispatch=REVERSE, .jobs=1},
        {"pool-two", .jobs=1, .max_threads=2},
        {"pool-three", .jobs=1, .max_threads=3},
        {"pool-four", .jobs=1, .max_threads=4},
        {"pool-eight", .jobs=1, .max_threads=8},
        {"reader-arrived-after-plan", .jobs=1, .joined_reader=true},
        {"owner-error", .first=EIO, .expected=EIO, .jobs=1},
        {"helper-error", .second=ENOMEM, .expected=ENOMEM, .jobs=1},
        {"lower-error-first", .dispatch=REVERSE, .first=EIO, .second=ENOMEM, .expected=EIO, .jobs=1},
#if EXPECTED_SLICES == 4
        {"last-error", .fourth=ENOMEM, .expected=ENOMEM, .jobs=1},
        {"middle-errors", .dispatch=REVERSE, .second=EINVAL, .third=EIO, .fourth=ENOMEM,
            .expected=EINVAL, .jobs=1},
        {"tail-errors", .dispatch=REVERSE, .third=ENOMEM, .fourth=EIO, .expected=ENOMEM, .jobs=1},
#endif
        {"pool-error", .dispatch=FAILED, .expected=ENOMEM, .jobs=1},
        {"incomplete", .dispatch=INCOMPLETE, .expected=EIO, .jobs=1},
        {"last-exact", .device_bytes=SIZE+PAGE, .blocks=257, .jobs=1},
        {"device-short-byte", .device_bytes=SIZE+PAGE-1, .expected=EIO, .no_io=true},
        {"device-too-small", .device_bytes=SIZE-1, .expected=EIO, .no_io=true},
        {"container-short-block", .blocks=256, .expected=EIO, .no_io=true},
        {"container-start-outside", .blocks=1, .expected=EIO, .no_io=true},
        {"address-wrap", .layout=WRAP, .blocks=UINT64_MAX, .device_bytes=UINT64_MAX,
            .expected=EIO, .no_io=true},
        {"unknown-size", .unknown_size=true},
        {"bad-pool-item", .dispatch=BAD_ITEM, .expected=EIO, .jobs=1, .no_io=true},
        {"bad-pool-worker", .dispatch=BAD_WORKER, .expected=EIO, .jobs=1, .no_io=true},
        {"no-pool", .no_pool=true},
        {"no-helper", .no_helper=true},
        {"no-data-callback", .no_data=true},
        {"no-scratch", .no_scratch=true, .expected=ENOMEM},
        {"ordinary", .unselected=true},
        {"other-block-size", .larger_blocks=true},
        {"unaligned", .offset=15},
        {"clipped", .short_by=7},
        {"fragmented", .layout=SPLIT},
        {"tail-hole", .layout=HOLE},
        {"sparse", .layout=ZERO},
        {"plan-error", .layout=BROKEN, .expected=EINVAL},
        {"empty-plan", .layout=EMPTY, .expected=EIO},
#if !defined(_WIN32)
        {"concurrent", .dispatch=CONCURRENT, .jobs=1},
        {"concurrent-error", .dispatch=CONCURRENT, .first=EINVAL, .second=ENOMEM, .expected=EINVAL, .jobs=1},
#endif
    };
    for (size_t i=0; i<sizeof(tests)/sizeof(tests[0]); i++) check(tests[i]);
    /* Fail at the first and last 4 KiB block of each quarter. */
    const unsigned bad[]={1,64,65,128,129,192,193,256};
    for (unsigned i=0; i<sizeof(bad)/sizeof(bad[0]); ++i)
        check((struct scenario){"verification-error", .dispatch=REVERSE,
            .expected=EIO, .jobs=1, .bad_block=bad[i]});
    return 0;
}
"""


POOL_STUBS = r"""
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <stdbool.h>
#define __unused __attribute__((unused))
typedef int wait_result_t;
typedef int32_t SInt32;
typedef uint32_t UInt32;
typedef char *caddr_t;
#define PRIBIO 0
#define OSIncrementAtomic(p) __atomic_fetch_add((p),1,__ATOMIC_RELAXED)
static bool OSCompareAndSwap(UInt32 old, UInt32 n, volatile UInt32 *p) {
    return __atomic_compare_exchange_n(p,&old,n,0,__ATOMIC_RELAXED,__ATOMIC_RELAXED);
}
static pthread_mutex_t apfs_pool_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t available = PTHREAD_COND_INITIALIZER, drained = PTHREAD_COND_INITIALIZER;
#define lck_mtx_lock(m) assert(!pthread_mutex_lock(m))
#define lck_mtx_unlock(m) assert(!pthread_mutex_unlock(m))
static bool shutdown_pool;
static void msleep(void *channel, pthread_mutex_t *lock, int prio, const char *site, void *timeout) {
    bool owner = !strcmp(site,"apfs_pjob");
    if (!shutdown_pool) assert(!pthread_cond_wait(owner ? &drained : &available,lock));
    if (shutdown_pool) {
        assert(!owner);
        lck_mtx_unlock(lock);
        pthread_exit(NULL);
    }
}
static void wakeup_one(caddr_t addr) { assert(!pthread_cond_signal(&available)); }
static void wakeup(void *addr) { assert(!pthread_cond_broadcast(&drained)); }
struct apfs_nx { uint32_t requests, parallel_max; };
"""

POOL_CASES = r"""
static void *helper(void *arg) { apfs_pool_thread(NULL, 0); return NULL; }
struct sample { unsigned seen[4], active, entered, force, items; };
static int claim(void *arg, uint32_t item, uint32_t worker) {
    struct sample *s = arg;
    assert(item < s->items && worker < s->items);
    assert(!__atomic_fetch_add(&s->seen[item],1,__ATOMIC_RELAXED));
    __atomic_add_fetch(&s->active,1,__ATOMIC_RELAXED);
    __atomic_add_fetch(&s->entered,1,__ATOMIC_RELEASE);
    if (s->force) {
        while (__atomic_load_n(&s->entered,__ATOMIC_ACQUIRE)<s->force) sched_yield();
    }
    if (worker) sched_yield();
    __atomic_sub_fetch(&s->active,1,__ATOMIC_RELAXED);
    return item ? 0 : EIO;
}
static struct apfs_nx shared = {.parallel_max=6};
static void *submit(void *arg) {
    for (unsigned i=0; i<500; ++i) {
        struct sample s = {.items = i%2 ? 2 : 4};
        uint32_t count = __atomic_add_fetch(&shared.requests,1,__ATOMIC_RELAXED);
        assert(count>=1 && count<=4);
        uint32_t n = apfs_worker_share(&shared);
        assert(n==6 || n==3 || n==2 || n==1);
        assert(apfs_parallel(NULL,s.items,s.items,claim,&s)==EIO);
        assert(!s.active && s.entered==s.items);
        for (unsigned j=0; j<s.items; ++j) assert(s.seen[j]==1);
        __atomic_sub_fetch(&shared.requests,1,__ATOMIC_RELAXED);
    }
    return NULL;
}
int main(void) {
    const uint32_t expected[] = {6,6,3,2,1,1,1,0};
    for (unsigned i=0; i<sizeof(expected)/sizeof(expected[0]); ++i) {
        shared.requests=i;
        assert(apfs_worker_share(&shared)==expected[i]);
    }
    shared.requests=0;
    apfs_par_max=6;
    apfs_pool_threads=apfs_par_max-1;
    pthread_t workers[5],owners[4];
    for(unsigned i=0; i<apfs_pool_threads; i++)
        assert(!pthread_create(&workers[i],NULL,helper,NULL));
    struct sample four = {.items = 4, .force = 4};
    assert(apfs_parallel(NULL,4,4,claim,&four)==EIO);
    assert(!four.active && four.entered==4);
    for(unsigned i=0; i<4; i++) assert(!pthread_create(&owners[i],NULL,submit,NULL));
    for(unsigned i=0; i<4; i++) assert(!pthread_join(owners[i],NULL));
    lck_mtx_lock(&apfs_pool_lock);
    assert(!apfs_pool_jobs && !shared.requests);
    shutdown_pool=true;
    assert(!pthread_cond_broadcast(&available));
    lck_mtx_unlock(&apfs_pool_lock);
    for(unsigned i=0; i<apfs_pool_threads; i++) assert(!pthread_join(workers[i],NULL));
    puts("PASS actual pool with 4 submitters, 5 helpers, 2001 joins and 6004 unique claims");
    return 0;
}
"""

# The actual APFS library and pool run together. A synthetic host device
# models the 128 KiB serialized transport and checks every 4 KiB SHA-256
# outside its lock. No handset data or signing material is needed.
POOL_INTEGRITY = r"""
#include <openssl/sha.h>
enum { PAGE=4096, SIZE=1024*1024, TRANSFER=32*PAGE };
static unsigned char media[SIZE], dst[SIZE], hashes[SIZE/PAGE][SHA256_DIGEST_LENGTH];
static unsigned visits[SIZE/PAGE], commands;
static pthread_mutex_t transport = PTHREAD_MUTEX_INITIALIZER;
static void *helper(void *arg) { apfs_pool_thread(NULL, 0); return NULL; }
static int verified(void *ctx, uint64_t offset, void *data, size_t length) {
    assert(length == SIZE/4 && offset % length == 0 && offset <= SIZE-length);
    assert(data == dst+offset);
    unsigned char bounce[TRANSFER], digest[SHA256_DIGEST_LENGTH];
    for (size_t pos=0; pos<length; pos+=TRANSFER) {
        assert(!pthread_mutex_lock(&transport));
        memcpy(bounce, media+offset+pos, TRANSFER);
        ++commands;
        assert(!pthread_mutex_unlock(&transport));
        for (unsigned j=0; j<TRANSFER; j+=PAGE) {
            unsigned block=(offset+pos+j)/PAGE;
            assert(!__atomic_fetch_add(&visits[block], 1, __ATOMIC_RELAXED));
            assert(SHA256(bounce+j, PAGE, digest));
            if (memcmp(digest, hashes[block], sizeof(digest))) return EIO;
        }
        memcpy((unsigned char *)data+pos, bounce, TRANSFER);
    }
    return 0;
}
int main(void) {
    for (unsigned i=0; i<SIZE; ++i) media[i]=(unsigned char)(i*23 + (i>>12)*57);
    for (unsigned i=0; i<SIZE/PAGE; ++i) assert(SHA256(media+i*PAGE, PAGE, hashes[i]));
    struct apfs_nx nx = {.dev={.size=SIZE, .read_data=verified}, .block_size=PAGE,
        .block_count=SIZE/PAGE, .requests=1, .parallel=apfs_parallel, .parallel_max=6};
    apfs_par_max=6;
    apfs_pool_threads=5;
    pthread_t workers[5];
    for (unsigned i=0; i<5; ++i) assert(!pthread_create(&workers[i],NULL,helper,NULL));
    const int faults[]={-1,0,63,64,127,128,191,192,255,-1};
    for (unsigned i=0; i<sizeof(faults)/sizeof(faults[0]); ++i) {
        int bad=faults[i];
        uint64_t calls=0, bytes=0;
        memset(visits,0,sizeof(visits));
        memset(dst,0xa5,sizeof(dst));
        commands=0;
        if (bad>=0) media[bad*PAGE+17]^=1;
        int error=nx_boot_read_round(&nx,0,dst,&calls,&bytes);
        assert(calls==4 && bytes==SIZE && !apfs_pool_jobs);
        if (bad>=0) {
            assert(error==EIO && visits[bad]==1);
            for (unsigned j=0; j<TRANSFER; ++j) assert(dst[(bad/32)*TRANSFER+j]==0xa5);
            media[bad*PAGE+17]^=1;
        } else {
            assert(!error && commands==8 && !memcmp(media,dst,SIZE));
            for (unsigned j=0; j<SIZE/PAGE; ++j) assert(visits[j]==1);
        }
    }
    lck_mtx_lock(&apfs_pool_lock);
    shutdown_pool=true;
    assert(!pthread_cond_broadcast(&available));
    lck_mtx_unlock(&apfs_pool_lock);
    for (unsigned i=0; i<5; ++i) assert(!pthread_join(workers[i],NULL));
    puts("PASS 4 slices, 8 serialized transfers, 256 page hashes and 8 corruption cases");
}
"""


@unittest.skipUnless(links['CC'], 'C compiler required')
class BootRead(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith('linux') and Path('/usr/include/openssl/sha.h').is_file(),
                         'requires Linux, pthreads and OpenSSL headers')
    def test_verified_quarters_with_real_pool(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            links['stage'](root)
            staged = root/'alias'
            build = links['BUILD']
            build['stage'](root/'src'/build['REL'], staged, links['ROOT'], app_alias=True)
            vfs = (staged/'apfs_vfsops.c').read_text()
            pool = links['section'](vfs, 'struct apfs_pjob {', '/*\n * The helpers, once')
            source = staged/'pool-check.c'
            source.write_text(POOL_STUBS.split('struct apfs_nx {')[0] +
                              '#include "apfs_lib.c"\n' + pool + POOL_INTEGRITY)
            exe = root/'pool-check'
            subprocess.run([links['CC'], '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-Wno-unused-parameter', '-Wno-unused-function', '-Wno-sign-compare',
                            '-ffunction-sections', '-fdata-sections', '-Wl,--gc-sections', '-pthread',
                            *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG', '-DNX769J_APFS_APP_ALIAS=1',
                            '-DNX769J_APFS_BOOT_QUARTERS=1', source, '-lcrypto', '-o', exe], check=True)
            subprocess.run([exe], check=True, timeout=30)

    @unittest.skipIf(os.name == 'nt', 'pthread worker model requires POSIX')
    def test_worker_pool_and_reader_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            staged = links['stage'](root)
            lib = (staged/'apfs_lib.c').read_text()
            vfs = (staged/'apfs_vfsops.c').read_text()
            share = links['section'](lib, 'static uint32_t\napfs_worker_share(', '/*\n * Do the `n` jobs')
            pool = links['section'](vfs, 'struct apfs_pjob {', '/*\n * The helpers, once')
            source = root/'worker.c'
            source.write_text(POOL_STUBS + share + pool + POOL_CASES)
            exe = root/'worker'
            subprocess.run([links['CC'], '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                            '-Wno-unused-parameter', '-O2', '-pthread',
                            *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG',
                            source, '-o', exe], check=True)
            subprocess.run([exe], check=True, timeout=30)

    def test_boot_extents(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = (links['stage'](root)/'apfs_lib.c').read_text()
            section = links['section']
            run = section(src, 'struct apfs_run {', '/*\n * Where [off, off + len)')
            fetch = section(src, 'static int\ndev_read_data(', 'int\napfs_readlink(')
            plain = section(src, '#define NX_BOOT_HALF', 'int\napfs_read_file(')
            main = root/'boot_read.c'
            main.write_text(STUBS + run + PLAN + fetch + plain + CASES)
            exe = root/'boot_read.exe'
            threads = ['-pthread'] if os.name != 'nt' else []
            for slices in (2, 4):
                with self.subTest(slices=slices):
                    flags = ['-DNX769J_APFS_BOOT_QUARTERS=1'] if slices == 4 else []
                    subprocess.run([links['CC'], '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                                    '-Wno-unused-parameter', '-O2', *threads,
                                    *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG',
                                    f'-DEXPECTED_SLICES={slices}', *flags, main, '-o', exe], check=True)
                    subprocess.run([exe], check=True, timeout=30)


class BootSelection(unittest.TestCase):
    def test_quarters_are_opt_in_and_independent_of_signature_pool(self):
        enabled = links['BUILD']['boot_quarters_enabled']
        for pool in ('0', '1'):
            base = {'NX769J_CS_POOL': pool}
            self.assertFalse(enabled(base))
            for value in ('0', '1'):
                self.assertEqual(enabled({**base, 'NX769J_APFS_BOOT_QUARTERS': value}), value == '1')
            for value in ('', '2', 'true', 1, True):
                with self.assertRaises(ValueError):
                    enabled({**base, 'NX769J_APFS_BOOT_QUARTERS': value})


if __name__ == '__main__':
    unittest.main()

