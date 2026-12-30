"""Run the original and patched XNU native-page verifier on a Linux host.

Set NX769J_VERIFY_XNU to a prepared pre-patch XNU tree. Optionally set
NX769J_VERIFY_DYLD to the extracted 24A446 dyld_shared_cache_arm64e.01 and
NX769J_VERIFY_CANDIDATE to the final prepared tree to check the replay.
CC, CFLAGS and TMPDIR select the host compiler, instrumentation and scratch area.
"""
import hashlib
import os
from pathlib import Path
import runpy
import shlex
import struct
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parents[1] / 'patches/xnu-12377/nx769j-resident-parallel-verify.patch'
UBC = Path('bsd/kern/ubc_subr.c')
DYLD_SHA256 = '50f8a3a098ebc097ac729ee85e9199fcbf3419b8e9e4cfa6f256f4c6b5848074'


def section(text, start, end):
    index = text.index(start)
    return text[index:text.index(end, index)]


def dyld_input(path):
    """Pin the whole fixture and locate its original embedded CodeDirectory."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('expected an extracted regular cache file')
    with path.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != DYLD_SHA256:
            raise ValueError('unexpected 24A446 subcache SHA-256')
        f.seek(40)
        offset, size = struct.unpack('<QQ', f.read(16))
        f.seek(offset)
        signature = f.read(size)
        magic, length, count, slot, start = struct.unpack_from('>5I', signature)
        if magic != 0xfade0cc0 or length > size or not count or slot:
            raise ValueError('unexpected signature envelope')
        magic, cd_size, slots, limit, width, kind, shift = struct.unpack_from(
            '>II20xIIBBxB', signature, start)
        if (magic, slots, limit, width, kind, shift) != (0xfade0c02, 8013, offset, 32, 2, 14):
            raise ValueError('unexpected CodeDirectory')
        if start + cd_size > length:
            raise ValueError('truncated CodeDirectory')
        f.seek(0)
        pages = hashlib.sha256()
        for pos in range(0, limit, 4096):
            pages.update(hashlib.sha256(f.read(min(4096, limit - pos))).digest())
    print(f'24A446 source={DYLD_SHA256} bytes={limit} slots={slots} pages={limit // 4096} '
          f'table={pages.hexdigest()}', flush=True)
    return [path, str(offset + start), pages.hexdigest()]


def harness(source, header, pool=''):
    """Use XNU's own bounds checks, hash lookup, declarations and verifier."""
    records = section(header, 'typedef struct __CodeDirectory {', 'typedef struct __BlobIndex {')
    records += section(header, 'typedef struct __SC_Scatter {', '\n\n')
    ranges = section(source, 'static boolean_t\ncs_valid_range(', 'uint8_t\ncs_hash_type(')
    lookup = section(source, 'static const unsigned char *\nhashes(', '\n/*')
    native = section(source, 'unsigned long cs_validate_page_no_hash =',
                     'static boolean_t\ncs_validate_hash(')
    call = section(source, '/* Authenticate before publishing the signed object', '\n#endif\n\n\t/*')
    return '\n'.join([HOST, records, ranges, lookup, MODEL, pool, native, ENTRY, call, CASES])


def pool_source(tmp):
    """Use the same pinned scheduler and synchronous join as APFS reads."""
    tests = runpy.run_path(str(PATCH.parents[2]/'scripts/test_nx769j_apfs_boot_read.py'))
    links = tests['links']
    staged = links['stage'](tmp)
    pool = section((staged/'apfs_vfsops.c').read_text(), 'struct apfs_pjob {', '/*\n * The helpers, once')
    bridge = (PATCH.parents[2]/'package/storage/Nx769jBootPool.inc').read_text()
    return tests['POOL_STUBS'] + pool + bridge + r"""
static pthread_t helpers[5];
static void *help(void *arg) { apfs_pool_thread(NULL,0); return NULL; }
static void start_helpers(void) {
    apfs_par_max=6;
    apfs_pool_threads=apfs_par_max-1;
    for (unsigned i=0; i<5; i++) assert(!pthread_create(&helpers[i],NULL,help,NULL));
}
static void stop_helpers(void) {
    lck_mtx_lock(&apfs_pool_lock);
    assert(!apfs_pool_jobs);
    shutdown_pool=true;
    assert(!pthread_cond_broadcast(&available));
    lck_mtx_unlock(&apfs_pool_lock);
    for (unsigned i=0; i<5; i++) assert(!pthread_join(helpers[i],NULL));
}
static unsigned pooled;
static int checked_pool(uint32_t n, nx_boot_job_t fn, void *arg) {
    unpublished();
    assert(n==8 && length==1024*1024 && allocated && preemption_enabled());
    pooled++;
    submitted++;
    completed++;
    return nx769j_boot_parallel(n,fn,arg);
}
#define nx769j_boot_parallel checked_pool
"""


HOST = r"""
#include <arpa/inet.h>
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <openssl/sha.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#define TRUE true
#define FALSE false
#define MIN(a,b) ((a)<(b)?(a):(b))
#define ntohll be64toh
#define XNU_NATIVE_CS_HASH_CACHE 1
#define os_atomic_add(p,v,o) __atomic_add_fetch(p,v,__ATOMIC_RELAXED)
#define os_atomic_inc(p,o) os_atomic_add(p,1,o)
#define os_mul_overflow __builtin_mul_overflow
#define os_add_overflow __builtin_add_overflow
#define round_page_overflow(v,p) __builtin_add_overflow((v),(-(v))&PAGE_MASK,p)
enum { PAGE_SHIFT=12, PAGE_SIZE=4096, PAGE_MASK=4095, CS_HASH_MAX_SIZE=48,
       CS_SUPPORTSSCATTER=0x20100, CS_SUPPORTSCODELIMIT64=0x20300, EBADEXEC=85,
       KERN_SUCCESS=0, VM_PROT_READ=1, UIO_READ=0, IO_NOCACHE=1 };
typedef bool boolean_t;
typedef int kern_return_t;
typedef size_t vm_size_t;
typedef uintptr_t vm_offset_t;
typedef const uint8_t *vnode_t;
static int cs_debug;
"""


MODEL = r"""
struct cs_blob {
    const CS_CodeDirectory *csb_cd;
    const struct cs_hash *csb_hashtype;
    off_t csb_base_offset;
    unsigned csb_hash_pageshift, csb_hash_firstlevel_pageshift;
    const char *csb_mem_kaddr;
    size_t csb_mem_size;
    const uint8_t *csb_native4k_hashes;
    size_t csb_native4k_hashes_size, csb_native4k_hash_count;
};
enum mode { RUN, CANCEL, WAIT, FINISHED, MIX, EXCLUDED, EXEC, ARCH, NO_IRQ, NO_PREEMPT, NO_CALL,
            NO_STORAGE, NO_BUFFER, READ_ERROR, SHORT_READ, PROTECT_ERROR };
static enum mode mode;
static size_t limit, position, length, bad1, bad2;
static unsigned reads, allocated, submitted, canceled, completed, expected_calls;
static bool outstanding, protected, live_storage;
static uint8_t *io_buffer;
static struct cs_blob *target;
static pthread_t owner;
static void owner_only(void) { assert(pthread_equal(owner,pthread_self())); }
static void unpublished(void) {
    owner_only();
    assert(!outstanding && !target->csb_native4k_hashes &&
           !target->csb_native4k_hashes_size && !target->csb_native4k_hash_count);
}

/* Exercise all three cancel_wait outcomes with real pthread workers. A held
 * worker is already executing, and may touch the chunk only during the wait. */
#if NX769J_PARALLEL_CS && !TEST_ORIGINAL
typedef void *thread_call_param_t;
enum { THREAD_CALL_PRIORITY_KERNEL=1, THREAD_CALL_OPTIONS_ONCE=1 };
typedef struct call {
    void (*fn)(void *,void *);
    void *arg;
    pthread_t worker;
    enum mode action;
    atomic_bool started, release;
} *thread_call_t;
static bool preemption_enabled(void) { return mode!=NO_IRQ && mode!=NO_PREEMPT; }
static thread_call_t thread_call_allocate_with_options(void (*fn)(void *,void *),
                                                       void *arg, int priority, int options) {
    unpublished();
    assert(priority==THREAD_CALL_PRIORITY_KERNEL && options==THREAD_CALL_OPTIONS_ONCE);
    assert(preemption_enabled() && !allocated && mode!=EXCLUDED && limit>32*1024*1024);
    if (mode==NO_CALL) return NULL;
    thread_call_t call=calloc(1,sizeof(*call));
    assert(call);
    call->fn=fn;
    call->arg=arg;
    allocated++;
    return call;
}
static void *worker(void *p) {
    thread_call_t call=p;
    if (call->action==WAIT) {
        atomic_store(&call->started,true);
        while (!atomic_load(&call->release)) sched_yield();
    }
    call->fn(call->arg,NULL);
    return NULL;
}
static bool thread_call_enter(thread_call_t call) {
    unpublished();
    assert(allocated && length>16384);
    call->action=mode==MIX ? (enum mode)(submitted%4) : mode;
    submitted++;
    outstanding=true;
    if (call->action!=CANCEL) {
        atomic_store(&call->started,false);
        atomic_store(&call->release,false);
        assert(!pthread_create(&call->worker,NULL,worker,call));
        if (call->action==WAIT) while (!atomic_load(&call->started)) sched_yield();
        if (call->action==FINISHED) assert(!pthread_join(call->worker,NULL));
    }
    return false;
}
static bool thread_call_cancel_wait(thread_call_t call) {
    owner_only();
    assert(outstanding && preemption_enabled());
    if (call->action==CANCEL) canceled++;
    else {
        atomic_store(&call->release,true);
        if (call->action!=FINISHED) assert(!pthread_join(call->worker,NULL));
        completed++;
    }
    outstanding=false;
    return call->action==CANCEL;
}
static bool thread_call_free(thread_call_t call) {
    owner_only();
    assert(call && allocated==1 && !outstanding);
    allocated--;
    free(call);
    return true;
}
#endif

/* Only the owner may read or reuse a chunk. Never write the input mapping. */
uint64_t mach_absolute_time(void) { static uint64_t tick; return ++tick; }
#define kmem_alloc(map,p,n,f,t) alloc_storage(p,n)
static int alloc_storage(vm_offset_t *p, size_t n) {
    unpublished();
    assert(!live_storage && n && !(n&PAGE_MASK));
    if (mode==NO_STORAGE) return 1;
    void *mem=mmap(NULL,n,PROT_READ|PROT_WRITE,MAP_ANONYMOUS|MAP_PRIVATE,-1,0);
    assert(mem!=MAP_FAILED);
    *p=(vm_offset_t)mem;
    live_storage=true;
    return 0;
}
#define kmem_free(map,p,n) free_storage((void *)(p),n)
static void free_storage(void *p, size_t n) {
    owner_only();
    assert(!outstanding && live_storage && !munmap(p,n));
    live_storage=false;
}
#define kalloc_data(n,f) (io_buffer=mode==NO_BUFFER ? NULL : malloc(n))
#define kfree_data(p,n) do { owner_only(); assert(!outstanding && (p)==io_buffer); \
                             free(io_buffer); io_buffer=NULL; } while(0)
#define mach_vm_protect(map,p,n,maximum,prot) make_readonly((void *)(p),n,maximum,prot)
static int make_readonly(void *p, size_t n, bool maximum, int prot) {
    unpublished();
    assert(!protected && !maximum && prot==VM_PROT_READ && position+length==limit);
    if (mode==PROTECT_ERROR) return 1;
    assert(!mprotect(p,n,PROT_READ));
    protected=true;
    return 0;
}
#define vn_rdwr(op,v,p,n,off,s,flags,cred,r,proc) read_chunk(op,v,(uint8_t *)(p),n,off,flags,r)
static int read_chunk(int op, vnode_t v, uint8_t *p, size_t n, off_t off, int flags, int *r) {
    unpublished();
    position+=length;
    length=n;
    reads++;
    assert(op==UIO_READ && p==io_buffer && off==target->csb_base_offset+(off_t)position);
    assert(n==MIN(1024*1024,limit-position) && flags==(limit>32*1024*1024 ? IO_NOCACHE : 0));
    if (reads==2 && mode==READ_ERROR) return ENXIO;
    if (reads==2 && mode==SHORT_READ) { *r=1; return 0; }
    if (n>16384) expected_calls++;
    memcpy(p,v+position,n);
    if (bad1>=position && bad1<position+n) p[bad1-position]^=1;
    if (bad2>=position && bad2<position+n) p[bad2-position]^=1;
    return 0;
}

/* Each signed block must match its own slot before any derived page is
 * hashed. Keep separate counters for every block to catch repeats and gaps. */
enum { BLOCK=16384, WIDTH=32 };
static uint8_t *coverage;
union cs_hash_union { struct { const uint8_t *p; size_t n; } input; };
static void init(void *ctx) { ((union cs_hash_union *)ctx)->input.p=NULL; }
static void update(void *ctx, const void *data, size_t size) {
    union cs_hash_union *c=ctx;
    assert(!c->input.p && size);
    c->input.p=data;
    c->input.n=size;
}
static void finish(void *digest, void *ctx) {
    union cs_hash_union *c=ctx;
    const uint8_t *p=c->input.p;
    size_t n=c->input.n, off=position+(size_t)(p-io_buffer);
    assert(off>=position && off+n<=position+length);
    unsigned state=coverage[off/BLOCK];
    if (!state) assert(off%BLOCK==0 && n==MIN(BLOCK,limit-off));
    else {
        assert(state>=2 && off%BLOCK==(state-2)*PAGE_SIZE && n==MIN(PAGE_SIZE,limit-off));
    }
    coverage[off/BLOCK]++;
    assert(SHA256(p,n,digest));
}
static const struct cs_hash md={2,WIDTH,WIDTH,init,update,finish};
static int compare_slot(const uint8_t *expected, const uint8_t *digest, size_t n) {
    const uint8_t *base=(const uint8_t *)target->csb_cd+ntohl(target->csb_cd->hashOffset);
    size_t slot=(size_t)(expected-base)/WIDTH;
    assert(n==WIDTH && expected==base+slot*WIDTH && slot<(limit+BLOCK-1)/BLOCK);
    assert(coverage[slot]==1);
    int error=memcmp(expected,digest,n);
    if (!error) coverage[slot]++;
    return error;
}
#define bcmp compare_slot
"""


ENTRY = r"""
/* Compile the actual conditional and error handling in ubc_cs_blob_add. */
#define CPU_TYPE_ANY (-1)
#define cputype (mode==ARCH ? 0 : CPU_TYPE_ANY)
#define imgp (mode==EXEC)
#define proc_getpid(p) (mode==EXCLUDED ? 2 : 1)
#define tmp_blob (*target)
static int invoke(vnode_t vp) {
    int error;
"""


CASES = r"""
    return 0;
out:
    return error;
}
static unsigned cases, jobs, joins, cancels;
static void check(vnode_t input, const CS_CodeDirectory *cd, enum mode action,
                  int failure, size_t first, size_t second, const char *page_digest) {
    mode=action;
    limit=ntohl(cd->codeLimit);
    size_t slots=(limit+BLOCK-1)/BLOCK, pages=(limit+PAGE_MASK)/PAGE_SIZE;
    coverage=calloc(slots,1);
    assert(coverage);
    struct cs_blob blob={
        .csb_cd=cd, .csb_hashtype=&md, .csb_hash_pageshift=14,
        .csb_base_offset=page_digest ? 0 : 2*PAGE_SIZE,
        .csb_mem_kaddr=(const char *)cd, .csb_mem_size=ntohl(cd->length),
    };
    target=&blob;
    position=length=reads=submitted=completed=canceled=expected_calls=0;
    protected=false;
#if NX769J_CS_POOL
    pooled=0;
#endif
    bad1=first;
    bad2=second;
    cs_native4k_full_blocks=cs_validate_page_bad_hash=cs_native4k_ready_blobs=cs_native4k_bytes=0;
#if NX769J_PARALLEL_CS && !TEST_ORIGINAL
    cs_native4k_submitted=cs_native4k_canceled=cs_native4k_completed=0;
#endif
    int status=invoke(input);
    assert(status==failure && !allocated && !outstanding && !io_buffer);
    assert(cs_native4k_bytes==position+length);
    assert(submitted==canceled+completed);
#if NX769J_PARALLEL_CS && !TEST_ORIGINAL
    bool eligible=limit>CS_NATIVE4K_UNCACHED && !(mode>=EXCLUDED && mode<=NO_CALL);
    assert(submitted==(eligible ? expected_calls : 0));
    assert(submitted==cs_native4k_submitted && completed==cs_native4k_completed &&
           canceled==cs_native4k_canceled);
#if NX769J_CS_POOL
    if (mode==CANCEL) assert(canceled+pooled==submitted);
    if (eligible && !failure) assert(pooled==limit/CS_NATIVE4K_CHUNK);
#else
    if (mode==CANCEL) assert(canceled==submitted);
#endif
    if (mode==WAIT || mode==FINISHED || mode==RUN) assert(completed==submitted);
#endif
    jobs+=submitted;
    joins+=completed;
    cancels+=canceled;
    printf("case %u status=%d reads=%u bytes=%zu blocks=%lu bad=%lu ready=%lu\n",
           ++cases,status,reads,(size_t)cs_native4k_bytes,cs_native4k_full_blocks,
           cs_validate_page_bad_hash,cs_native4k_ready_blobs);
    if (failure) {
        unpublished();
        assert(!live_storage && !protected && !cs_native4k_ready_blobs);
        assert(cs_validate_page_bad_hash==(first<limit ? 1UL : 0UL));
        if (first<limit) {
            assert(cs_native4k_full_blocks==first/BLOCK && coverage[first/BLOCK]==1);
        }
    } else {
        assert(protected && live_storage && cs_native4k_ready_blobs==1);
        assert(cs_native4k_full_blocks==slots && !cs_validate_page_bad_hash);
        assert(blob.csb_native4k_hash_count==pages && position+length==limit);
        assert(blob.csb_native4k_hashes_size==((pages*WIDTH+PAGE_MASK)&~(size_t)PAGE_MASK));
        for (size_t i=0; i<slots; i++) {
            assert(coverage[i]==2+(MIN(BLOCK,limit-i*BLOCK)+PAGE_MASK)/PAGE_SIZE);
        }
        const uint8_t *table=blob.csb_native4k_hashes;
        uint8_t sum[WIDTH];
        for (size_t i=0; i<limit; i+=PAGE_SIZE) {
            assert(SHA256(input+i,MIN(PAGE_SIZE,limit-i),sum));
            assert(!memcmp(table+i/PAGE_SIZE*WIDTH,sum,WIDTH));
        }
        assert(SHA256(table,pages*WIDTH,sum));
        char hex[WIDTH*2+1];
        for (unsigned i=0; i<WIDTH; i++) sprintf(hex+2*i,"%02x",sum[i]);
        if (page_digest) assert(!strcmp(hex,page_digest));
        printf("table slots=%zu pages=%zu sha256=%s\n",slots,pages,hex);
        free_storage((void *)table,blob.csb_native4k_hashes_size);
    }
    target=NULL;
    free(coverage);
}

static void real_input(char **argv) {
    int fd=open(argv[1],O_RDONLY|O_NOFOLLOW);
    struct stat st;
    assert(fd>=0 && !fstat(fd,&st) && S_ISREG(st.st_mode));
    size_t size=st.st_size;
    const uint8_t *data=mmap(NULL,size,PROT_READ,MAP_PRIVATE,fd,0);
    assert(data!=MAP_FAILED && !close(fd));
    size_t offset=strtoull(argv[2],NULL,10);
    assert(offset+sizeof(CS_CodeDirectory)<size);
    const CS_CodeDirectory *cd=(const CS_CodeDirectory *)(data+offset);
    assert(ntohl(cd->length)<=size-offset && ntohl(cd->codeLimit)<offset);
    check(data,cd,RUN,0,SIZE_MAX,SIZE_MAX,argv[3]);
    check(data,cd,MIX,0,SIZE_MAX,SIZE_MAX,argv[3]);
    check(data,cd,WAIT,EBADEXEC,ntohl(cd->codeLimit)-1,SIZE_MAX,argv[3]);
    assert(!munmap((void *)data,size));
}

int main(int argc, char **argv) {
    setbuf(stdout,NULL);
    owner=pthread_self();
#if NX769J_CS_POOL
    start_helpers();
#endif
    const size_t big=CS_NATIVE4K_UNCACHED+2*BLOCK+PAGE_SIZE+1;
    const size_t sizes[]={1,4095,4096,4097,16383,16384,16385,
        CS_NATIVE4K_CHUNK-1,CS_NATIVE4K_CHUNK,CS_NATIVE4K_CHUNK+1,
        CS_NATIVE4K_UNCACHED,CS_NATIVE4K_UNCACHED+1,CS_NATIVE4K_UNCACHED+BLOCK+1,big};
    uint8_t *data=malloc(big);
    assert(data);
    for (size_t i=0; i<big; i++) data[i]=(uint8_t)(i*31+(i>>12)+(i>>20));
    CS_CodeDirectory *cd=calloc(1,sizeof(*cd)+((big+BLOCK-1)/BLOCK)*WIDTH);
    assert(cd);
    cd->version=htonl(0x20400);
    cd->hashOffset=htonl(sizeof(*cd));
    cd->hashSize=WIDTH;
    cd->hashType=2;
    cd->pageSize=14;
    for (unsigned i=0; i<sizeof(sizes)/sizeof(*sizes); i++) {
        size_t size=sizes[i], slots=(size+BLOCK-1)/BLOCK;
        cd->length=htonl(sizeof(*cd)+slots*WIDTH);
        cd->codeLimit=htonl(size);
        cd->nCodeSlots=htonl(slots);
        for (size_t off=0; off<size; off+=BLOCK)
            assert(SHA256(data+off,MIN(BLOCK,size-off),(uint8_t *)(cd+1)+off/BLOCK*WIDTH));
        check(data,cd,RUN,0,SIZE_MAX,SIZE_MAX,NULL);
    }
    for (enum mode m=CANCEL; m<=NO_CALL; m++) check(data,cd,m,0,SIZE_MAX,SIZE_MAX,NULL);
    check(data,cd,NO_STORAGE,ENOMEM,SIZE_MAX,SIZE_MAX,NULL);
    check(data,cd,NO_BUFFER,ENOMEM,SIZE_MAX,SIZE_MAX,NULL);
    check(data,cd,READ_ERROR,ENXIO,SIZE_MAX,SIZE_MAX,NULL);
    check(data,cd,SHORT_READ,EIO,SIZE_MAX,SIZE_MAX,NULL);
    check(data,cd,PROTECT_ERROR,EPERM,SIZE_MAX,SIZE_MAX,NULL);
    for (enum mode m=RUN; m<=FINISHED; m++) {
        check(data,cd,m,EBADEXEC,0,SIZE_MAX,NULL);
        check(data,cd,m,EBADEXEC,32*BLOCK,SIZE_MAX,NULL);
        check(data,cd,m,EBADEXEC,31*BLOCK+1,63*BLOCK,NULL);
        check(data,cd,m,EBADEXEC,big-1,SIZE_MAX,NULL);
    }
    cd->length=htonl(ntohl(cd->length)-1);
    check(data,cd,WAIT,EBADEXEC,SIZE_MAX,SIZE_MAX,NULL);
    cd->nCodeSlots=htonl(1);
    check(data,cd,RUN,ENOTSUP,SIZE_MAX,SIZE_MAX,NULL);
    free(cd);
    free(data);
    if (argc==4) real_input(argv);
#if NX769J_CS_POOL
    stop_helpers();
#endif
    printf("results cases=%u submitted=%u completed=%u canceled=%u\n",cases,jobs,joins,cancels);
    /* Both serial controls must fail this scheduling requirement only after
     * passing the entire integrity, error propagation and lifetime suite. */
    return jobs && joins && cancels ? 0 : 42;
}
"""


def exercise(tmp, label, code, header, fixture):
    output = tmp / label
    command = [os.environ.get('CC', 'cc'), '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
               '-pthread', *shlex.split(os.environ.get('CFLAGS', '')), '-UNDEBUG',
               f'-DNX769J_PARALLEL_CS={int(label != "disabled")}',
               f'-DNX769J_CS_POOL={int(label == "worker-pool")}', '-Wno-unused-parameter',
               f'-DTEST_ORIGINAL={int(label == "baseline")}', '-x', 'c', '-', '-lcrypto', '-o', output]
    pool = pool_source(tmp/'pool') if label == 'worker-pool' else ''
    subprocess.run(command, input=harness(code, header, pool), text=True, check=True)
    result = subprocess.run([output, *fixture], capture_output=True, text=True, timeout=180)
    if result.stderr or result.returncode != (0 if label in ('parallel', 'worker-pool') else 42):
        raise AssertionError(f'{label} exit {result.returncode}\n{result.stdout[-1200:]}\n{result.stderr}')
    lines = result.stdout.splitlines()
    print(label, hashlib.sha256(code.encode()).hexdigest(), lines[-1],
          f'scheduling_exit={result.returncode}', flush=True)
    return [line for line in lines if line.startswith(('case ', 'table '))]


class ParallelVerify(unittest.TestCase):
    def test_patch_scope(self):
        paths = [line for line in PATCH.read_text().splitlines() if line.startswith('diff --git ')]
        self.assertEqual(paths, [f'diff --git a/{UBC.as_posix()} b/{UBC.as_posix()}'])

    @unittest.skipUnless(os.getenv('NX769J_VERIFY_XNU'), 'set NX769J_VERIFY_XNU to pre-patch XNU')
    def test_serial_and_parallel(self):
        tree = Path(os.environ['NX769J_VERIFY_XNU'])
        original = (tree / UBC).read_text()
        header = (tree / 'osfmk/kern/cs_blobs.h').read_text()
        path = os.getenv('NX769J_VERIFY_DYLD')
        fixture = dyld_input(path) if path else []
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            original_rows = exercise(tmp, 'baseline', original, header, fixture)
            (tmp / UBC).parent.mkdir(parents=True)
            (tmp / UBC).write_text(original)
            subprocess.run(['git', 'apply', '--whitespace=error', '-'], cwd=tmp,
                           input=PATCH.read_text(), text=True, check=True)
            patched = (tmp / UBC).read_text()
            self.assertEqual(original[original.index('static boolean_t\ncs_validate_hash('):],
                             patched[patched.index('static boolean_t\ncs_validate_hash('):])
            final = os.getenv('NX769J_VERIFY_CANDIDATE')
            if final:
                # The optional pipeline is a later, separately reviewable
                # patch. Compare either prepared revision exactly.
                if (Path(final) / UBC).read_text() != patched:
                    pipeline = PATCH.with_name('nx769j-resident-cs-pipeline.patch')
                    subprocess.run(['git', 'apply', '--whitespace=error', str(pipeline)],
                                   cwd=tmp, check=True)
                    patched = (tmp / UBC).read_text()
                self.assertEqual((Path(final) / UBC).read_text(), patched)
            for label in ('disabled', 'parallel', 'worker-pool'):
                with self.subTest(build=label):
                    rows = exercise(tmp, label, patched, header, fixture)
                    self.assertEqual(original_rows, rows)


if __name__ == '__main__':
    unittest.main()
