"""Replay the selected signature read through the staged APFS vnode.

NX769J_SYSTEM_OS and NX769J_VERIFY_DYLD optionally select the unmounted
24A446 SystemOS and its independently extracted .01 subcache.
"""
import hashlib
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE/'test_nx769j_apfs_nocache.py'))
LINKS = BASE['links']
BUILD = LINKS['BUILD']
section = LINKS['section']
OPT = 'NX769J_CS_DIRECT_READ'
PATCH = HERE.parent/'patches/xnu-12377/nx769j-resident-cs-pipeline.patch'


HOST = r'''
#include <pthread.h>
#include <stdlib.h>
#define CS_NATIVE4K_CHUNK APFS_IOBUF_DEFAULT
enum { CHUNK=CS_NATIVE4K_CHUNK, UIO_READ=0 };
static _Alignas(4096) uint8_t allocation[CHUNK+8192];
static uint8_t *const dst=allocation+4096;
static unsigned direct,moves,nested,other,deny,headers;
static int extra_flags,iovs=1,wrong_base,wrong_offset,wrong_len,wrong_dir;
static uint64_t cs_native4k_read_ticks,cs_native4k_bytes,ticks;
#define mach_absolute_time() (++ticks)
#define current_thread() pthread_self()
#define current_proc() 7
#define vfs_context_current() 12
#define vfs_context_ucred(c) ((c)+1)
#define uio_iovcnt(u) iovs
#define uio_curriovlen(u) ((u)->resid-wrong_len)
#define uio_curriovbase(u) ((uintptr_t)(u)->base+wrong_base)
#define uio_rw(u) wrong_dir
static void advance(uio_t u,int n) {
    assert(trace.locks==trace.unlocks && n>0 && n<=u->resid);
    u->base+=n; u->offset+=n; u->resid-=n;
}
static void uio_update(uio_t u,size_t n) {
    ++direct;
    advance(u,n);
}
static int uiomove(caddr_t src,int count,uio_t u) {
    assert(src==(caddr_t)buf && count<=u->resid);
    if (++moves==trace.copy_error) return EFAULT;
    memcpy(u->base,src,count);
    advance(u,count);
    return 0;
}
static int vn_rdwr(int,vnode_t,caddr_t,int,off_t,int,int,int,int *,int);
static int apfs_read_cached(struct apfs_mount *am,vnode_t vp,uio_t u,
        struct apfs_inode *ino,uint64_t s,uint64_t *cached,uint64_t *filled) {
    abort();
}
#ifndef SYSTEM_VOLUME
static int apfs_read_file_io(struct apfs_vol *vol,struct apfs_inode *ino,struct apfs_cfile *cf,
        uint64_t pos,uint8_t *p,size_t n,size_t *got,bool pair) {
    assert(trace.locks==trace.unlocks+1 && n<=CHUNK);
    if (p!=buf) assert(p==dst && pair && n==CHUNK && (pos%4096)==0);
    ++trace.rounds;
    *got=MIN(n,(cf->compressed && cf->size ? cf->size : ino->size)-pos);
    if (trace.rounds==trace.zero_read) *got=0;
    if (trace.rounds==1 && trace.short_read) *got=trace.short_read;
    if (trace.rounds==trace.read_error) {
        memset(p,0xba,n/4); /* a completed quarter before a later failure */
        return EIO;
    }
    for (size_t j=0;j<*got;j++) p[j]=(uint8_t)((pos+j)^((pos+j)>>16));
    return 0;
}
#endif
'''

REPLAY = r'''
static struct apfs_mount am={.am_ubc_read=1,.am_iobuf_size=CHUNK};
static struct vnode file={.mount=&am,.ubc=1};
static int last_resid;
static off_t nested_offset;
static void *same_request(void *unused) {
    uint64_t start,end;
    struct nx_cs_stats stats={0};
    assert(!nx_cs_read_full(&file,nested_offset,dst,&start,&end,&stats));
    assert(!direct && moves==1);
    return NULL;
}
static int vn_rdwr(int op,vnode_t vp,caddr_t base,int n,off_t off,int seg,int flags,
                   int cred,int *resid,int proc) {
    ++headers;
    assert(op==UIO_READ && vp==&file && flags==IO_NOCACHE && seg==UIO_SYSSPACE);
    assert(cred==13 && proc==7 && n==CHUNK);
    if (deny) { *resid=n; return EACCES; }
    if (nested || other) {
        nested_offset=off;
        if (nested) { nested=0; same_request(NULL); }
        if (other) {
            pthread_t t;
            other=0;
            assert(!pthread_create(&t,NULL,same_request,NULL) && !pthread_join(t,NULL));
        }
    }
    struct uio u={.uio_segflg=seg,.offset=off+wrong_offset,.resid=n,.base=(uint8_t*)base};
    struct vnop_read_args a={vp,&u,flags|extra_flags};
    int err=apfs_vnop_read(&a);
    assert(u.offset==off+wrong_offset+n-u.resid && u.base==(uint8_t*)base+n-u.resid);
    *resid=last_resid=(int)u.resid;
    return err;
}
static int scan(uint8_t *p,uint64_t offset) {
    uint64_t start,end;
    struct nx_cs_stats stats={0};
    int err=nx_cs_read_full(&file,offset,p,&start,&end,&stats);
    assert(end>start && stats.read==end-start && trace.locks==trace.unlocks);
    assert(trace.gets==trace.puts+trace.no_buffer);
    /* The caller charges every attempt, even a rejected range. */
    assert(cs_native4k_bytes==((uint64_t)headers+(offset==UINT64_MAX))*CHUNK);
#if NX769J_CS_DIRECT_READ
    assert(!nx_cs_read.thread && !nx_cs_read.vp && !nx_cs_read.dst && !nx_cs_read.offset);
    assert(!nx_cs_read.complete && !nx_cs_read.nested);
#endif
    return err;
}
'''

CASES = r'''
static void prepare(void) {
    trace=(typeof(trace)){0};
    direct=moves=nested=other=deny=headers=cs_native4k_bytes=0;
    wrong_base=wrong_len=wrong_offset=wrong_dir=extra_flags=0;
    iovs=pid=1;
    am.am_nx.requests=0;
    file.an_ino=(struct apfs_inode){.obj_id=42,.has_dstream=true,.size=3*CHUNK};
    file.an_cf=(struct apfs_cfile){.ready=true,.obj_id=42};
    file.an_size=file.an_ino.size;
    memset(allocation,0xcc,sizeof(allocation));
}
static void compressed(void) {
    static uint32_t offsets[48],lengths[48];
    prepare();
    file.an_ino.has_dstream=false;
    file.an_ino.size=0;
    file.an_cf=(struct apfs_cfile){.ready=true,.obj_id=42,.compressed=true,
        .type=APFS_DECMPFS_TYPE_LZBITMAP_RSRC,.in_rsrc=true,.size=file.an_size,
        .rsrc_id=43,.rsrc_size=CHUNK,.piece_count=48,.piece_off=offsets,.piece_len=lengths};
}
static void match(size_t offset,size_t n) {
    for (size_t i=0;i<n;i++) assert(dst[i]==(uint8_t)((offset+i)^((offset+i)>>16)));
    assert(dst[-1]==0xcc && dst[n]==0xcc);
}
#define FALLBACK(change) do { prepare(); change; assert(!scan(dst,0) && moves && !direct); } while (0)
int main(void) {
    prepare();
    assert(!scan(dst,CHUNK) && !last_resid && am.am_read_bytes==CHUNK);
    match(CHUNK,CHUNK);
#if NX769J_CS_DIRECT_READ
    assert(direct==1 && !moves);
    prepare(); nested=1; assert(!scan(dst,0) && direct==1 && moves==1);
    prepare(); other=1; assert(!scan(dst,0) && direct==1 && moves==1);
    prepare(); trace.short_read=17003;
    assert(!scan(dst,0) && direct==1 && moves==1 && !last_resid); match(0,CHUNK);
    prepare(); trace.short_read=123; trace.read_error=2;
    assert(scan(dst,0)==EIO && direct==1 && !moves && last_resid==CHUNK-123); match(0,123);
    prepare(); trace.short_read=42; trace.zero_read=2;
    assert(scan(dst,0)==EIO && direct==1 && last_resid==CHUNK-42);
    prepare(); trace.read_error=1;
    assert(scan(dst,0)==EIO && !direct && !moves && last_resid==CHUNK);
    assert(!scan(dst,0) && direct==1); match(0,CHUNK);
    prepare(); deny=1; assert(scan(dst,0)==EACCES && !trace.gets);
    prepare(); trace.no_buffer=1; assert(scan(dst,0)==ENOMEM && !trace.puts);
    prepare(); iovs=2; trace.copy_error=1;
    assert(scan(dst,0)==EFAULT && !direct && last_resid==CHUNK);
    FALLBACK(pid=2);
    FALLBACK(file.an_cf.ready=false);
    FALLBACK(file.an_cf.compressed=true);
    compressed(); assert(!scan(dst,CHUNK) && direct==1 && !moves); match(CHUNK,CHUNK);
    compressed(); trace.read_error=1;
    assert(scan(dst,CHUNK)==EIO && last_resid==CHUNK && !direct && !moves);
    compressed(); assert(!scan(dst,4096) && !direct && moves==1);
    FALLBACK(compressed(); file.an_cf.ready=false);
    FALLBACK(compressed(); file.an_cf.obj_id++);
    FALLBACK(compressed(); file.an_cf.type=13);
    FALLBACK(compressed(); file.an_cf.in_rsrc=false);
    FALLBACK(compressed(); file.an_cf.rsrc_id=0);
    FALLBACK(compressed(); file.an_cf.rsrc_size=0);
    FALLBACK(compressed(); file.an_cf.piece_off=NULL);
    FALLBACK(compressed(); file.an_cf.piece_len=NULL);
    FALLBACK(compressed(); file.an_cf.ra_filling=true);
    FALLBACK(compressed(); file.an_cf.size--);
    FALLBACK(compressed(); file.an_cf.piece_count--);
    FALLBACK(file.an_ino.has_dstream=false);
    FALLBACK(file.an_ino.obj_id++);
    FALLBACK(file.an_size--);
    FALLBACK(wrong_offset=4096);
    FALLBACK(wrong_base=4096);
    FALLBACK(wrong_len=1);
    FALLBACK(wrong_dir=1);
    FALLBACK(iovs=2);
    FALLBACK(extra_flags=1);
    FALLBACK(am.am_nx.requests=1);
    assert(am.am_nx.requests==1 && moves==8);
    prepare(); assert(!scan(dst+1,0) && !direct && moves==1);
    prepare(); assert(!scan(dst,1) && !direct && moves==1);
    prepare(); file.an_size=file.an_ino.size=CHUNK-1;
    assert(scan(dst,0)==EIO && last_resid==1 && !direct && moves==1); match(0,CHUNK-1);
    prepare(); assert(scan(dst,UINT64_MAX)==EINVAL && !headers);
    /* An ordinary syscall with the same tuple cannot reuse an expired grant. */
    prepare(); int residual;
    assert(!vn_rdwr(UIO_READ,&file,(caddr_t)dst,CHUNK,0,UIO_SYSSPACE,IO_NOCACHE,13,&residual,7));
    assert(!direct && moves==1 && !residual);
#else
    assert(!direct && moves==1);
#endif
}
'''

VOLUME = r'''
static unsigned dispatches;
static int dispatch(void *ctx,uint32_t n,uint32_t workers,
                    int (*fn)(void *,uint32_t,uint32_t),void *arg) {
    assert(n==4 && workers==4);
    ++dispatches;
    for (unsigned i=n;i>0;i--) assert(!fn(arg,i-1,i-1));
    return 0;
}
int main(int argc,char **argv) {
    assert(argc==3);
    struct stat st;
    int fd=open_file(argv[1],&st);
    struct apfs_dev dev={&fd,st.st_size,disk,disk,NULL};
    struct apfs_nx nx;
    assert(!apfs_nx_open(&nx,&dev) && !apfs_vol_open(&nx,0,&am.am_vol));
    nx.parallel=dispatch; nx.parallel_max=4; nx.requests=1;
    uint64_t id;
    uint8_t type;
    assert(!apfs_path_lookup(&am.am_vol,"/System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64e.01",&id,&type));
    assert(!apfs_inode_get(&am.am_vol,id,&file.an_ino));
    assert(!apfs_inode_size(&am.am_vol,&file.an_ino,&file.an_size));
    reference_fd=open_file(argv[2],&st);
    assert(file.an_size==(uint64_t)st.st_size && file.an_size==8013*16384+262144);
    for (unsigned i=0;i<125;i++) {
        off_t off=(off_t)i*CHUNK;
        assert(!scan(dst,off));
        assert(pread(reference_fd,reference,CHUNK,off)==CHUNK && !memcmp(dst,reference,CHUNK));
    }
    assert(direct==124 && moves==1 && dispatches==125 && am.am_read_bytes==125u*CHUNK);
    printf("PASS .01 direct=%u buffered=%u quarters=%u bytes=%llu\n",direct,moves,
           dispatches*4,(unsigned long long)am.am_read_bytes);
    apfs_cfile_fini(&file.an_cf);
    apfs_nx_close(&nx);
    close(fd); close(reference_fd);
}
'''


def exercise(root, direct, files=()):
    build = root/('direct' if direct else 'standard')
    BUILD['stage'](root/'src'/BUILD['REL'], build, HERE.parent, app_alias=True, cs_direct=direct)
    ops = (build/'apfs_vnops.c').read_text()
    header = (build/'apfs.h').read_text()
    constants = section(header, '#define APFS_IOBUF_DEFAULT', '#define APFS_IOBUF_KEEP')
    start = '#if defined(NX769J_CS_DIRECT_READ)' if direct else 'static int\napfs_read_direct('
    reads = section(ops, start, 'static int\napfs_vnop_pagein(')
    stub = BASE['STUBS'].split('#ifndef SYSTEM_VOLUME\nstatic int apfs_read_file_io(')[0]
    stub = stub.replace('struct uio {', 'struct uio {uint8_t *base;')
    stub = stub.replace('struct apfs_inode {', 'struct apfs_inode {uint64_t obj_id; bool has_dstream;')
    stub = stub.replace('struct apfs_cfile { int unused;', '''#define APFS_DECMPFS_TYPE_LZBITMAP_RSRC 14
#define APFS_DECMPFS_BLOCK_SIZE 65536
struct apfs_cfile {
    uint64_t obj_id,size,rsrc_id,rsrc_size;
    uint32_t type,piece_count,*piece_off,*piece_len;
    bool ready,compressed,in_rsrc,ra_filling;''')
    additions = '\n'.join(line[1:] for line in PATCH.read_text().splitlines() if line.startswith('+'))
    caller = section(additions, 'struct nx_cs_stats {', '/* Two independent APFS jobs.')
    cases = BASE['VOLUME'].split('int main(')[0] + VOLUME if files else CASES
    (build/'scan.c').write_text(constants + stub + HOST + reads + caller + REPLAY + cases)
    flags = (['-DSYSTEM_VOLUME', '-DNX769J_APFS_BOOT_QUARTERS=1', 'apfs_zbitmap.c',
              '-l:libdeflate.so.0', '-lz', '-lcrypto'] if files else [])
    subprocess.run([LINKS['CC'], '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror', '-pthread',
                    '-Wno-unused-parameter', '-Wno-unused-function', '-Wno-sign-compare',
                    *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG', f'-D{OPT}={int(direct)}',
                    'scan.c', *flags, '-o', 'scan'], cwd=build, check=True, timeout=45)
    subprocess.run([build/'scan', *files], cwd=build, check=True, timeout=60)


class DirectScan(unittest.TestCase):
    def test_selection(self):
        gate = BUILD['cs_direct_enabled']
        spec = dict(XNU_RESIDENT_IO='1', UNIXNU_IPSW_BUILD='24A446', UNIXNU_XNU_ARCH='arm64e',
                    UNIXNU_IOS_VERSION='27.0', NX769J_APFS_APP_ALIAS='1', NX769J_CS_POOL='1',
                    NX769J_CS_PIPELINE='1', NX769J_APFS_BOOT_QUARTERS='1', NX769J_UFS_ROOT_PAIR='1',
                    NX769J_ROOT_VERIFY_PAIR='1', NX769J_RESIDENT_SHA2='1')
        self.assertFalse(gate({}))
        self.assertFalse(gate(spec))
        self.assertTrue(gate({**spec, OPT: '1'}))
        with self.assertRaises(ValueError):
            gate({**spec, OPT: '2'})
        for field in spec:
            with self.subTest(field=field), self.assertRaises(ValueError):
                gate({**spec, OPT: '1', field: '0'})

    def test_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            LINKS['stage'](root)
            for direct in (False, True):
                with self.subTest(direct=direct):
                    exercise(root, direct)

    @unittest.skipUnless(os.getenv('NX769J_SYSTEM_OS') and os.getenv('NX769J_VERIFY_DYLD'),
                         'set NX769J_SYSTEM_OS and NX769J_VERIFY_DYLD for the .01 comparison')
    def test_volume(self):
        files = [Path(os.environ[v]).absolute() for v in ('NX769J_SYSTEM_OS', 'NX769J_VERIFY_DYLD')]
        self.assertTrue(all(f.is_file() and not f.is_symlink() for f in files))
        with files[1].open('rb') as f:
            self.assertEqual(hashlib.file_digest(f, 'sha256').hexdigest(),
                             '50f8a3a098ebc097ac729ee85e9199fcbf3419b8e9e4cfa6f256f4c6b5848074')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            LINKS['stage'](root)
            exercise(root, True, files)


if __name__ == '__main__':
    unittest.main()
