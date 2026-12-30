"""Replay Resident pair verification with the pinned APFS pool and VerifiedRoot.

Set NX769J_ROOT_TREE to the resolved UniXNU tree and NX769J_REFERENCE to the
NX789J checkout. Use CXXFLAGS for both C and C++ host instrumentation.
"""
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / 'scripts'
BUILD = runpy.run_path(str(HERE/'build-nx769j-sheng-ufs.py'))
POOL = runpy.run_path(str(HERE/'test_nx769j_parallel_verify.py'))
SHA = runpy.run_path(str(HERE/'test_nx769j_resident_sha2.py'))
CC = os.environ.get('CC') or shutil.which('cc')
CXX = os.environ.get('CXX') or shutil.which('c++')


def sha_source():
    # Keep the adapter's preemption, CPU self-check and fallback branches.
    # Replace the ARM system register reads and model per-thread register state.
    adapter = '\n'.join(s for s in SHA['ADAPTER'].read_text().splitlines()
                        if not s.startswith('#include') and '"=r"(' not in s)
    adapter = adapter.replace('uint64_t el, isar, cpacr, pfr;', '')
    model = SHA['MODEL'].replace('static int bad, calls, pinned, cpu, off, irq, noints;',
                                  'static _Thread_local int bad, calls, pinned, cpu, off, irq, noints;')
    model = model.replace('(++*(p))', '__atomic_add_fetch(p,1,__ATOMIC_RELAXED)')
    model = model.replace('(*(p))', '__atomic_load_n(p,__ATOMIC_RELAXED)')
    model = model.replace('(*(p)|=(v))', '__atomic_or_fetch(p,v,__ATOMIC_RELAXED)')
    return model + adapter + r'''
void cpu_state(int id,int mode) {
    assert(!pinned);
    cpu=id;off=mode==1;irq=mode==2;noints=mode==3;bad=mode==4;
}
int can_preempt(void) {return preemption_enabled();}
int in_irq(void) {return ml_at_interrupt_context();}
int interrupts(void) {return ml_get_interrupts_enabled();}
int simd_pinned(void) {return pinned;}
unsigned failed_cpus(void) {return nx_sha2_failed;}
'''


def scheduler(tmp):
    source = POOL['pool_source'](tmp).split('static pthread_t helpers[5];', 1)[0]
    return '#define nx769j_boot_parallel real_pool\n' + source + r'''
static pthread_t helpers[5];
static void *help(void *arg) {apfs_pool_thread(NULL,0);return NULL;}
void start_pool(unsigned n) {
    assert(n<=5);
    apfs_par_max=n+1;
    apfs_pool_threads=n;
    for(unsigned i=0;i<n;i++)assert(!pthread_create(&helpers[i],NULL,help,NULL));
}
void stop_pool(void) {
    lck_mtx_lock(&apfs_pool_lock);
    assert(!apfs_pool_jobs);
    shutdown_pool=true;
    assert(!pthread_cond_broadcast(&available));
    lck_mtx_unlock(&apfs_pool_lock);
    for(unsigned i=0;i<apfs_pool_threads;i++)assert(!pthread_join(helpers[i],NULL));
}
'''


HOST = r'''
#include "verified_root.h"
#include <atomic>
#include <cassert>
#include <cerrno>
#include <chrono>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>
#include <mutex>
#include <openssl/sha.h>
#include <thread>

using Job=int (*)(void *,uint32_t,uint32_t);
extern "C" {
void start_pool(unsigned);
void stop_pool();
int real_pool(uint32_t,Job,void *);
void cpu_state(int,int);
int can_preempt(),in_irq(),interrupts(),simd_pinned();
unsigned failed_cpus();
}
#define preemption_enabled can_preempt
#define ml_at_interrupt_context in_irq
#define ml_get_interrupts_enabled interrupts
static thread_local int pid=1;
static int proc_selfpid() {assert(can_preempt() && !in_irq() && interrupts());return pid;}
using namespace std::chrono;
static uint64_t mach_absolute_time() {
    return duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count();
}
static void nanoseconds_to_absolutetime(uint64_t n,uint64_t *v) {*v=n;}
static void absolutetime_to_nanoseconds(uint64_t n,uint64_t *v) {*v=n;}
static char failure[192];
static void IOLog(const char *fmt,...) {
    if(!strstr(fmt,"ROOT_EVENT"))return;
    va_list ap;va_start(ap,fmt);vsnprintf(failure,sizeof failure,fmt,ap);va_end(ap);
}

constexpr size_t page=4096,quarter=64*page,span=4*quarter;
constexpr uint64_t NX_UNIXNU_BLOCKS=2*span/page,NX_READ_BLOCKS=32;
static uint8_t media[2*span],hashes[2][256*32];
static const uint64_t nxRootStart[]={0,span},nxRootBytes[]={span,span};
static vr_view views[2];
static bool online=true;
static std::atomic<unsigned> live,reads,jobs,fallbacks,arrivals,outer;
static std::atomic<unsigned> checked[256];
static void *IOMallocData(size_t n) {++live;return aligned_alloc(page,n);}
static void IOFreeData(void *p,size_t) {--live;free(p);}
static std::mutex nx_disk_lock;
static thread_local bool held;
static void lck_mtx_lock(std::mutex *m) {assert(!held);m->lock();held=true;}
static void lck_mtx_unlock(std::mutex *m) {assert(held);held=false;m->unlock();}
static bool stopped;
static int transfer,damage=-1,other=-1;
static bool disk_available() {assert(held);return !stopped;}
extern "C" {
int nx769j_resident_ufs_read_pair(uint64_t at,void *a,void *b) {
    assert(held && at+64<=NX_UNIXNU_BLOCKS);++reads;
    if(transfer)return transfer;
    memcpy(a,media+at*page,quarter/2);
    memcpy(b,media+(at+32)*page,quarter/2);
    for(int d:{damage,other})if(d>=0)static_cast<uint8_t *>(d<32?a:b)[(d%32)*page+3]^=1;
    return 0;
}
int nx769j_resident_ufs_read(uint64_t at,unsigned n,void *p) {
    assert(held && n<=32 && at+n<=NX_UNIXNU_BLOCKS);++reads;
    memcpy(p,media+at*page,n*page);return 1;
}
@DISK@
}

enum Mode { Normal, ForceBoth, Missing, Reject, WrongWorker, WrongItem, Reverse };
static Mode mode;
static int software(const void *p,size_t n,uint8_t *d) {
    assert(!held && !simd_pinned());++fallbacks;
    return SHA256(static_cast<const uint8_t *>(p),n,d)!=nullptr;
}
static const vr_crypto vr_xnu_crypto={software,nullptr};
static int check(const vr_view *view,uint64_t block,const void *p,size_t n,const vr_crypto *crypto) {
    assert(!held && !simd_pinned() && n==page && block<256);
    if(mode==ForceBoth && block%32==0) {
        ++arrivals;
        while(arrivals.load()!=2)std::this_thread::yield();
    }
    assert(checked[block]++==0);
    const int result=vr_verify_block(view,block,p,n,crypto);
    assert(!simd_pinned());
    return result;
}
#define vr_verify_block check
@ROOT@
#undef vr_verify_block

extern "C" int nx769j_boot_parallel(uint32_t n,Job fn,void *arg) {
    assert(n==2 && !held && !stopped && !transfer && can_preempt() && interrupts() && !in_irq());
    ++jobs;
    if(mode==Missing)return fn(arg,0,0);
    if(mode==WrongWorker)return fn(arg,0,2);
    if(mode==WrongItem)return fn(arg,2,0);
    if(mode==Reverse){assert(!fn(arg,1,0));return fn(arg,0,0);}
    const int result=real_pool(n,fn,arg);
    return mode==Reject?EIO:result;
}

static void reset() {
    for(auto &n:checked)n=0;
    failure[0]=0;damage=other=-1;transfer=0;stopped=false;
    reads=jobs=fallbacks=arrivals=0;pid=1;mode=Normal;cpu_state(0,0);
}
static void request(unsigned index=1,unsigned start=0,bool success=true,size_t bytes=quarter) {
    auto *dst=static_cast<uint8_t *>(aligned_alloc(page,quarter));
    assert(dst);memset(dst,0x59,quarter);
    assert(nx769j_verified_read(index,start*page,bytes,dst)==success);
    if(success)assert(!memcmp(dst,media+nxRootStart[index]+start*page,bytes));
    for(size_t i=success?bytes:0;i<quarter;i++)assert(dst[i]==0x59);
    assert(!held && !simd_pinned());
    free(dst);
}
static void coverage(unsigned count) {
    for(unsigned i=0;i<256;i++)assert(checked[i]==(i<count));
}
static void contexts() {
    reset();pid=2;request();assert(!jobs);coverage(64);
    reset();request(0);assert(!jobs);coverage(64);
    reset();request(1,0,true,quarter-page);assert(!jobs);coverage(63);
    reset();transfer=-1;request();assert(!jobs && reads==3);coverage(64);
    reset();transfer=1;request(1,0,false);assert(!jobs && reads==1);coverage(0);
    reset();stopped=true;request(1,0,false);assert(!jobs && !reads);coverage(0);
    for(int context:{1,2,3}) {
        reset();cpu_state(0,context);request();coverage(64);
        assert(!jobs && fallbacks==64);
    }
    reset();cpu_state(7,4);request();coverage(64);
    assert(jobs==1 && failed_cpus()==128 && fallbacks==64);
    reset();cpu_state(7,0);request();coverage(64);assert(fallbacks==64);
}
static void corruptions() {
    reset();mode=Reverse;damage=12;other=44;request(1,7,false);
    assert(strstr(failure,"stage=verify volume=1 block=19 count=1"));
    for(int d=0;d<64;d++) {
        reset();damage=d;request(1,0,false);
        assert(reads==1 && jobs==1);
        for(int i=0;i<64;i++)assert(checked[i]==(i/32!=d/32 || i<=d));
    }
    for(Mode f:{Missing,WrongWorker,WrongItem,Reject}) {
        reset();mode=f;request(1,0,false);
        assert(jobs==1 && reads==1);
    }
    assert(root_checks.pairs==69 && root_checks.errors==69);
    reset();request();coverage(64);
}
static int nested(void *,uint32_t item,uint32_t worker) {
    // Saturate the same pool with four outer reads. No fifth thread
    // can join an inner verifier until one outer request finishes.
    assert(item<4 && worker<4);
    ++outer;
    while(outer.load()!=4)std::this_thread::yield();
    request(1,item*64);
    return 0;
}
int main(int argc,char **argv) {
    assert(argc==2);
    for(size_t i=0;i<sizeof(media);i++)media[i]=uint8_t(i*71+i/page+31*(i/span));
    for(unsigned v=0;v<2;v++) {
        for(size_t i=0;i<span/page;i++)assert(SHA256(media+v*span+i*page,page,hashes[v]+i*32));
        views[v].hashes=hashes[v];views[v].block_count=span/page;views[v].image_bytes=span;
    }
    reset();
    if(!strcmp(argv[1],"contexts")) {
        start_pool(0);contexts();assert(!root_checks.helped && !root_checks.overlap);
    } else if(!strcmp(argv[1],"corruption")) {
        start_pool(5);corruptions();
    } else if(!strcmp(argv[1],"nested")) {
        start_pool(3);
        for(unsigned round=0;round<40;round++) {
            reset();outer=0;
            assert(!real_pool(4,nested,&outer));
            assert(jobs==4 && reads==4 && !fallbacks && live<=4);
            coverage(256);
        }
        assert(root_checks.pairs==160 && !root_checks.errors);
    } else if(!strcmp(argv[1],"overlap")) {
        start_pool(5);mode=ForceBoth;request();coverage(64);
        assert(arrivals==2 && jobs==1 && !fallbacks && root_checks.helped==1);
        assert(root_checks.overlap && root_checks.overlap<=root_checks.ticks);
    } else return 1;
    stop_pool();
    while(auto *p=root_scratch_take()) {
        for(size_t i=0;i<quarter/2;i++)assert(!p[i]);
        IOFreeData(p,quarter/2);
    }
    assert(!live);
}
'''


def reader():
    disk = (ROOT/'package/drivers/Nx769jResidentIo.c').read_text()
    disk = POOL['section'](disk, 'extern int nx769j_resident_ufs_read(', 'void nx769j_resident_stop(')
    source = (ROOT/'package/storage/Nx769jResidentRoot.cpp').read_text()
    loop = POOL['section'](source, '#if defined(NX769J_RESIDENT_SHA2)', 'extern "C" int nx769j_resident_volume_matches')
    return HOST.replace('@DISK@', disk).replace('@ROOT@', loop)


class Selection(unittest.TestCase):
    def test_resident_pipeline_only(self):
        select = BUILD['root_verify_pair_enabled']
        flags = dict(XNU_RESIDENT_IO='1', UNIXNU_IPSW_BUILD='24A446', NX769J_UFS_ROOT_PAIR='1',
                     NX769J_RESIDENT_SHA2='1', NX769J_CS_POOL='1', NX769J_CS_PIPELINE='1')
        self.assertFalse(select(flags, 'arm64e', '27.0'))
        self.assertFalse(select({'NX769J_ROOT_VERIFY_PAIR': '0'}, 'arm64', '16.5'))
        flags['NX769J_ROOT_VERIFY_PAIR'] = '1'
        self.assertTrue(select(flags, 'arm64e', '27.0'))
        for key in flags:
            invalid = 'true' if key == 'NX769J_ROOT_VERIFY_PAIR' else '0'
            with self.subTest(flag=key), self.assertRaisesRegex(ValueError, 'NX769J_ROOT_VERIFY_PAIR'):
                select({**flags, key: invalid}, 'arm64e', '27.0')
        for arch, ios in (('arm64', '27.0'), ('arm64e', '16.5')):
            with self.assertRaisesRegex(ValueError, 'NX769J_ROOT_VERIFY_PAIR'):
                select(flags, arch, ios)


@unittest.skipUnless(CC and CXX and os.name == 'posix', 'requires C, C++17, pthreads and OpenSSL')
class RootVerifyPair(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree = Path(os.getenv('NX769J_ROOT_TREE', ROOT.parent/'UniXNU'))
        kit = tree/'kits/VerifiedRoot'
        repo = Path(os.getenv('NX769J_REFERENCE', ROOT/'3rds/nx789j-hakios-ios26'))
        if not kit.is_dir() and not os.getenv('NX769J_ROOT_TREE'):
            raise unittest.SkipTest('set NX769J_ROOT_TREE to the resolved tree')
        if not repo.is_dir() and not os.getenv('NX769J_REFERENCE'):
            raise unittest.SkipTest('set NX769J_REFERENCE to the APFS reference')
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        work = Path(tmp.name)
        (work/'sha.c').write_text(sha_source())
        (work/'scheduler.c').write_text(scheduler(work))
        (work/'read.cpp').write_text(reader())
        flags = ['-O2', '-pthread', '-I', str((kit/'include').resolve()),
                 '-Wno-deprecated-declarations', *shlex.split(os.getenv('CXXFLAGS', '')), '-UNDEBUG']
        for source in (work/'sha.c', work/'scheduler.c', kit/'src/verified_root.c'):
            subprocess.run([CC, '-std=gnu11', *flags, '-c', str(source.resolve()), '-o', source.stem+'.o'],
                           cwd=work, check=True, timeout=40)
        cls.exe = work/'check'
        subprocess.run([CXX, '-std=c++17', *flags, '-DNX769J_UFS_ROOT_PAIR=1', '-DNX769J_RESIDENT_SHA2=1',
                        '-DNX769J_ROOT_VERIFY_PAIR=1', 'read.cpp', 'sha.o', 'scheduler.o', 'verified_root.o',
                        '-lcrypto', '-o', cls.exe], cwd=work, check=True, timeout=40)

    def test_owner_only_interrupts_cpu_fallback_and_shutdown(self):
        subprocess.run([self.exe, 'contexts'], check=True, timeout=20)

    def test_every_page_and_failed_join(self):
        subprocess.run([self.exe, 'corruption'], check=True, timeout=20)

    def test_nested_pool_exhaustion(self):
        subprocess.run([self.exe, 'nested'], check=True, timeout=20)

    def test_overlapping_halves(self):
        subprocess.run([self.exe, 'overlap'], check=True, timeout=20)


if __name__ == '__main__':
    unittest.main()
