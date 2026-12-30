"""Exercise the resident signature pipeline with the actual NX789J APFS worker pool.

NX769J_PIPELINE_XNU points to the prepared tree after parallel-verify and
before cs-pipeline. NX769J_VERIFY_DYLD selects the optional .01 subcache.
Tests only use temporary files and in-memory synthetic disk transfers.
"""
import hashlib
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import tempfile
import unittest


V = runpy.run_path(str(Path(__file__).with_name('test_nx769j_parallel_verify.py')))
PATCH = V['PATCH'].with_name('nx769j-resident-cs-pipeline.patch')
UBC = V['UBC']


# The existing fixture supplies the original signature checks, thread_call
# modes and per-page coverage accounting. Only extend its host environment.
STUBS = r"""
#include <time.h>
enum { CHUNK=1024*1024 };
static uint8_t *spare, *root_hashes;
static size_t buffer_at[2], buffer_size[2];
static unsigned second_attempts, ahead_reads, transport_calls;
static atomic_uint hashing, simultaneous;
static bool no_spare, wrong_file, writable, other_fs, skip_vnode, wrong_vnode, first_error, timeout_io, embedded;
static unsigned failing_read;
struct mount { const char *f_fstypename; };
typedef struct mount *mount_t;
static struct mount fs;
#define vnode_mount(vp) (skip_vnode ? NULL : &fs)
#define vnode_isreg(vp) (!wrong_file)
#define vfs_isrdonly(mp) (!writable)
#define vfs_statfs(mp) (mp)
#define current_proc() owner
#define proc_getpid(p) (mode==EXCLUDED ? 2 : 1)
static uint64_t mach_absolute_time(void) {
    struct timespec ts;
    assert(!clock_gettime(CLOCK_MONOTONIC,&ts));
    return (uint64_t)ts.tv_sec*1000000000u+ts.tv_nsec;
}
static uint8_t *alloc_io(size_t n) {
    unpublished();
    assert(n==CHUNK);
    if (mode==NO_BUFFER) return NULL;
    if (!io_buffer) return io_buffer=malloc(n);
    assert(!spare && !second_attempts++);
    if (no_spare) return NULL;
    return spare=malloc(n);
}
static void free_io(uint8_t *p, size_t n) {
    owner_only(); assert(n==CHUNK && !outstanding && !atomic_load(&hashing));
    if (spare) { assert(p==spare); free(p); spare=NULL; }
    else { assert(p==io_buffer); free(p); io_buffer=NULL; }
}
#define kalloc_data(n,f) alloc_io(n)
#define kfree_data(p,n) free_io(p,n)
"""


IO = r"""
static pthread_mutex_t device=PTHREAD_MUTEX_INITIALIZER;
struct read_job { uint8_t *out; const uint8_t *src; size_t bytes; unsigned seen[4]; };
static int read_part(void *context, uint32_t item, uint32_t worker_id) {
    struct read_job *job=context;
    assert(worker_id<4 && item<4 && !job->seen[item]++);
    uint8_t bounce[128*1024], check[32];
    for (unsigned round=0;round<2;++round) {
        size_t at=(2*item+round)*sizeof(bounce);
        assert(at+sizeof(bounce)<=job->bytes);
        assert(!pthread_mutex_lock(&device));
        memcpy(bounce,job->src+at,sizeof(bounce));
        ++transport_calls;
        assert(!pthread_mutex_unlock(&device));
        if (atomic_load(&hashing)) atomic_fetch_add(&simultaneous,1);
        for (size_t pos=0; pos<sizeof(bounce);pos+=4096) {
            assert(SHA256(bounce+pos,4096,check));
            assert(!memcmp(check,root_hashes+((position+at+pos)/4096)*32,32));
        }
        memcpy(job->out+at,bounce,sizeof(bounce));
    }
    return 0;
}
#define vn_rdwr(op,v,p,n,off,s,flags,cred,r,proc) read_chunk(op,v,(uint8_t *)(p),n,off,flags,r)
static int read_chunk(int op,vnode_t v,uint8_t *p,size_t n,off_t off,int flags,int *resid) {
    owner_only();
    assert(!target->csb_native4k_hashes && !protected);
    position+=length; length=n; ++reads;
    assert(op==UIO_READ && (p==io_buffer || (spare && p==spare)));
    assert(off==target->csb_base_offset+(off_t)position);
    assert(n==MIN(CHUNK,limit-position) && flags==(limit>32*CHUNK ? IO_NOCACHE : 0));
    if (outstanding) {
        assert(spare && n==CHUNK && reads>1 && p==(reads%2 ? io_buffer : spare));
        ++ahead_reads;
    }
    buffer_at[p==spare]=position;
    buffer_size[p==spare]=n;
    if (first_error && reads==1) return ENXIO;
    if (reads==failing_read && timeout_io) return ETIMEDOUT;
    if (reads==failing_read && mode==READ_ERROR) return ENXIO;
    if (reads==failing_read && mode==SHORT_READ) { *resid=1; return 0; }
    if (n>16384) expected_calls++;
    if (n==CHUNK) {
        struct read_job r={.out=p,.src=v+position,.bytes=n};
        assert(!apfs_parallel(NULL,4,4,read_part,&r));
        for(unsigned i=0;i<4;i++) assert(r.seen[i]==1);
    } else memcpy(p,v+position,n);
    if (bad1>=position && bad1<position+n) p[bad1-position]^=1;
    if (bad2>=position && bad2<position+n) p[bad2-position]^=1;
    return 0;
}
static unsigned pooled;
static int observed_pool(uint32_t n,nx_boot_job_t fn,void *arg) {
    assert(n==8 && allocated && preemption_enabled() && !protected && !target->csb_native4k_hashes);
    ++pooled;
    if (!spare || pooled==limit/CHUNK) {
        assert(!outstanding); owner_only();
        submitted++; completed++;
    }
    assert(!atomic_fetch_add(&hashing,1));
    int ret=nx769j_boot_parallel(n,fn,arg);
    assert(atomic_fetch_sub(&hashing,1)==1);
    return ret;
}
#define nx769j_boot_parallel observed_pool
"""


CHECK = r"""
    assert(status==failure && !allocated && !outstanding && !io_buffer && !spare);
    assert(cs_native4k_bytes==position+length && !atomic_load(&hashing));
    assert(submitted==completed+canceled && submitted==cs_native4k_submitted);
    assert(canceled==cs_native4k_canceled && completed==cs_native4k_completed);
    assert(!apfs_pool_jobs);
    bool eligible=limit>CS_NATIVE4K_UNCACHED && !(mode>=EXCLUDED && mode<=NO_CALL);
    bool use_two=NX769J_CS_PIPELINE && eligible && !target->csb_base_offset &&
        !wrong_file && !writable && !other_fs && !skip_vnode && !wrong_vnode &&
        ntohl(cd->identOffset)==88 && !memcmp((const char *)cd+88,"com.apple.dyld.cache.arm64e.universal",38) &&
        mode!=NO_BUFFER && mode!=NO_STORAGE && failure!=ENOTSUP;
    assert(second_attempts==use_two);
    if (!use_two || no_spare) assert(!ahead_reads);
    else if (!failure) assert(ahead_reads==limit/CHUNK-1 && pooled==limit/CHUNK);
    if (first_error) assert(reads==1 && !submitted);
    if (failure && first<limit && mode!=PROTECT_ERROR)
        assert(reads==MIN((limit+CHUNK-1)/CHUNK,first/CHUNK+1+
                      (use_two && !no_spare && first/CHUNK+1<limit/CHUNK ? 1u : 0u)));
    if (!failure) assert(transport_calls==8*(limit/CHUNK));
    if (!failure && eligible) assert(submitted==expected_calls);
    if (!failure && mode==RUN && page_digest)
        printf("BENCH ns=%llu reads=%u paired=%u overlapping_transfers=%u\n",
               (unsigned long long)elapsed,reads,ahead_reads,atomic_load(&simultaneous));
    free(root_hashes);
    root_hashes=NULL;
    jobs+=submitted; joins+=completed; cancels+=canceled;
    printf("result %u status=%d blocks=%lu bad=%lu ready=%lu\n",
           ++cases,status,cs_native4k_full_blocks,cs_validate_page_bad_hash,cs_native4k_ready_blobs);
"""


EXTRA = r"""
    no_spare=true; check(data,cd,RUN,0,SIZE_MAX,SIZE_MAX,NULL); no_spare=false;
    wrong_file=true; check(data,cd,RUN,0,SIZE_MAX,SIZE_MAX,NULL); wrong_file=false;
    writable=true; check(data,cd,RUN,0,SIZE_MAX,SIZE_MAX,NULL); writable=false;
    other_fs=true; check(data,cd,RUN,0,SIZE_MAX,SIZE_MAX,NULL); other_fs=false;
    skip_vnode=true; check(data,cd,RUN,0,SIZE_MAX,SIZE_MAX,NULL); skip_vnode=false;
    wrong_vnode=true; check(data,cd,RUN,0,SIZE_MAX,SIZE_MAX,NULL); wrong_vnode=false;
    embedded=true; check(data,cd,RUN,0,SIZE_MAX,SIZE_MAX,NULL); embedded=false;
    cd->identOffset=htonl(UINT32_MAX); check(data,cd,RUN,0,SIZE_MAX,SIZE_MAX,NULL);
    cd->identOffset=htonl(88);
    ((char *)cd)[88]='x'; check(data,cd,RUN,0,SIZE_MAX,SIZE_MAX,NULL); ((char *)cd)[88]='c';
    first_error=true; check(data,cd,RUN,ENXIO,SIZE_MAX,SIZE_MAX,NULL); first_error=false;
    for (unsigned page=1;page<=3;page++) {
        failing_read=page+1;
        check(data,cd,READ_ERROR,EBADEXEC,page*CHUNK-1,SIZE_MAX,NULL);
        check(data,cd,SHORT_READ,EBADEXEC,page*CHUNK-1,SIZE_MAX,NULL);
        timeout_io=true;
        check(data,cd,RUN,ETIMEDOUT,SIZE_MAX,SIZE_MAX,NULL);
        check(data,cd,WAIT,EBADEXEC,page*CHUNK-1,SIZE_MAX,NULL);
        check(data,cd,CANCEL,EBADEXEC,page*CHUNK-1,SIZE_MAX,NULL);
        timeout_io=false;
    }
    failing_read=2;
"""

def fixture(source, header, tmp):
    """Reuse the pre-pipeline host model and pinned APFS scheduler, not a second verifier."""
    pool = V['pool_source'](tmp).split('static unsigned pooled;', 1)[0]
    helpers = int(os.getenv('NX769J_VERIFY_HELPERS', '5'))
    if not 0 <= helpers <= 5:
        raise ValueError('Expected 0 to 5 APFS helpers')
    pool = pool.replace('apfs_par_max=6;', f'apfs_par_max={helpers+1};')
    pool = pool.replace('i<5; i++', 'i<apfs_pool_threads; i++')
    model = V['MODEL']
    model = model.replace('struct cs_blob {', 'struct cs_blob {\n    vnode_t csb_vnode;')
    model = model[:model.index('#define kalloc_data')] + model[model.index('#define mach_vm_protect'):]
    model = model.replace('uint64_t mach_absolute_time(void) { static uint64_t tick; return ++tick; }', STUBS)
    model = model[:model.index('#define vn_rdwr')] + pool + IO + model[model.index('/* Each signed block'):]
    first = model.index('    size_t n=c->input.n, off=position')
    last = model.index('    unsigned state=coverage', first)
    model = model[:first] + r"""
    const unsigned slot=(uintptr_t)p-(uintptr_t)io_buffer >= CHUNK;
    const uint8_t *begin=slot ? spare : io_buffer;
    size_t n=c->input.n, offset=(uintptr_t)p-(uintptr_t)begin;
    assert(begin && offset<buffer_size[slot] && n<=buffer_size[slot]-offset);
    size_t off=buffer_at[slot]+offset;
""" + model[last:]
    cases = V['CASES']
    cases = cases.replace('.csb_base_offset=page_digest ? 0 : 2*PAGE_SIZE,',
                          '.csb_base_offset=embedded ? 8192 : 0, .csb_vnode=wrong_vnode ? NULL : input,')
    cases = cases.replace('    int status=invoke(input);', r"""
    second_attempts=ahead_reads=transport_calls=0;
    atomic_store(&simultaneous,0);
    fs.f_fstypename=other_fs ? "hfs" : "apfs";
    // Model an existing authenticated digest table outside the timed
    // interval. Each transport read verifies its bounce bytes once.
    root_hashes=malloc(pages*32);
    assert(root_hashes);
    for(size_t page=0;page<pages;page++)
        assert(SHA256(input+page*4096,MIN(4096,limit-page*4096),root_hashes+page*32));
    const uint64_t before=mach_absolute_time();
    int status=invoke(input);
    const uint64_t elapsed=mach_absolute_time()-before;
""")
    cases = cases[:cases.index('    assert(status==failure')] + CHECK + cases[cases.index('    if (failure) {'):]
    cases = cases.replace('    owner=pthread_self();','    owner=pthread_self(); failing_read=2;')
    cases = cases.replace('sizeof(*cd)+((big+BLOCK-1)/BLOCK)*WIDTH','190+((big+BLOCK-1)/BLOCK)*WIDTH')
    cases = cases.replace('cd->hashOffset=htonl(sizeof(*cd));', r"""
    cd->hashOffset=htonl(190);
    cd->identOffset=htonl(88);
    memcpy((uint8_t *)cd+88, "com.apple.dyld.cache.arm64e.universal", 38);
""")
    cases = cases.replace('htonl(sizeof(*cd)+slots*WIDTH)', 'htonl(190+slots*WIDTH)')
    cases = cases.replace('(uint8_t *)(cd+1)+off/BLOCK*WIDTH', '(uint8_t *)cd+190+off/BLOCK*WIDTH')
    cases = cases.replace('    cd->length=htonl(ntohl(cd->length)-1);',
                          EXTRA + '\n    cd->length=htonl(ntohl(cd->length)-1);')
    return V['harness'](source, header).replace(V['MODEL'], model).replace(V['CASES'], cases)


def run(tmp, name, source, header, real):
    exe = tmp / name
    command = [os.getenv('CC', 'cc'), '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
               '-Wno-unused-parameter', '-Wno-unused-function', '-pthread', *shlex.split(os.getenv('CFLAGS', '')),
               '-UNDEBUG', '-DNX769J_PARALLEL_CS=1', '-DNX769J_CS_POOL=1', '-DNX769J_RESIDENT_IO=1',
               f'-DNX769J_CS_PIPELINE={int(name == "pipeline")}', '-DTEST_ORIGINAL=0',
               '-x', 'c', '-', '-lcrypto', '-o', exe]
    subprocess.run(command, input=fixture(source, header, tmp / ('pool-' + name)), text=True, check=True)
    output = subprocess.run([exe, *real], capture_output=True, text=True, timeout=240)
    if output.returncode or output.stderr:
        raise AssertionError(f'{name}: {output.returncode}\n{output.stdout[-1000:]}\n{output.stderr[-1100:]}')
    log = output.stdout.splitlines()
    for line in log:
        if line.startswith(('BENCH ', 'results ')):
            print(name, line, flush=True)
    records = [line for line in log if line.startswith(('result ', 'table '))]
    print(name, 'comparison', len(records), hashlib.sha256('\n'.join(records).encode()).hexdigest(), flush=True)
    activity = [line for line in log if line.startswith('NX769J CSPIPE ')]
    if name == 'pipeline':
        if not activity or not any(re.search(r'canceled=[1-9]', row) for row in activity):
            raise AssertionError('missing cancel fallback coverage')
    elif activity:
        raise AssertionError('pipeline enabled in a control')
    return records


class CachePipeline(unittest.TestCase):
    def test_scope(self):
        text = PATCH.read_text()
        self.assertEqual([line for line in text.splitlines() if line.startswith('diff --git ')],
                         [f'diff --git a/{UBC} b/{UBC}'])
        self.assertEqual((PATCH.parent/'series').read_text().splitlines().count(PATCH.name), 1)

    @unittest.skipUnless(os.environ.get('NX769J_PIPELINE_XNU'), 'set NX769J_PIPELINE_XNU to the pooled XNU source')
    def test_interleaved_scans(self):
        before = Path(os.environ['NX769J_PIPELINE_XNU'])
        source = (before / UBC).read_text()
        header = (before / 'osfmk/kern/cs_blobs.h').read_text()
        path = os.environ.get('NX769J_VERIFY_DYLD')
        real = V['dyld_input'](path) if path else []
        with tempfile.TemporaryDirectory(prefix='nx-cs-pipeline-') as folder:
            tmp = Path(folder)
            (tmp / UBC).parent.mkdir(parents=True)
            (tmp / UBC).write_text(source)
            subprocess.run(['git', 'apply', '--whitespace=error', str(PATCH)], cwd=tmp, check=True)
            after = (tmp / UBC).read_text()
            expected = run(tmp, 'before', source, header, real)
            for mode in ('off', 'pipeline'):
                with self.subTest(mode=mode):
                    self.assertEqual(expected, run(tmp, mode, after, header, real))


if __name__ == '__main__':
    unittest.main()
