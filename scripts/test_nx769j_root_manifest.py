"""Exercise the SHA-384 owner manifest path and the actual arm64e compressor.

NX769J_MANIFEST_OBJECTS selects a directory with Nx769jManifestSha384.o
from libShengUfs, XNU ccsha512_K.o and corecrypto ccsha384_initial_state.o.
"""
import hashlib
import os
from pathlib import Path
import runpy
import shlex
import shutil
import struct
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT / 'scripts/build-nx769j-sheng-ufs.py'))
SHA = runpy.run_path(str(ROOT / 'scripts/test_nx769j_resident_sha2.py'))
ADAPTER = ROOT / 'package/storage/Nx769jManifestSha384.inc'
RESIDENT = ROOT / 'package/storage/Nx769jResidentRoot.cpp'
OBJECTS = os.getenv('NX769J_MANIFEST_OBJECTS')
CXX = os.getenv('CXX') or shutil.which('c++')


HOST = r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <sys/types.h>
#include <vector>
#include <openssl/sha.h>

static thread_local unsigned pin, cpu, second, calls, bad, noext;
static thread_local bool irq, masked, off;
static unsigned fast, seen, checked, failed;
static thread_local uint64_t el=4, isar=2<<12, cpacr=3<<20, pfr;
#if NX769J_MANIFEST_HELPER
static void first_update();
#endif
static unsigned cpu_number() { assert(pin); return cpu; }
static void disable_preemption() { assert(!pin && !irq && !masked && !off); ++pin; }
static void enable_preemption() {
    assert(pin==1); --pin;
    if(calls==1) {cpu=second; if(noext) isar=1<<12;}
#if NX769J_MANIFEST_HELPER
    if(calls==1) first_update();
#endif
}
static bool preemption_enabled() { return !pin && !off; }
static bool ml_get_interrupts_enabled() { return !masked; }
static bool ml_at_interrupt_context() { return irq; }
static uint64_t mach_absolute_time() { static thread_local unsigned now; return ++now; }
static void absolutetime_to_nanoseconds(uint64_t t,uint64_t *ns) {*ns=t*1000;}
static void IOLog(const char *,unsigned volume,unsigned long long bytes,unsigned hw,
                  unsigned cpus,unsigned ok,unsigned err,unsigned long long us,unsigned long long peak) {
    assert(!pin && volume<2 && bytes>0 && us && peak<=1);
#if !NX769J_MANIFEST_HELPER
    assert(peak==(calls?1:0));
#endif
    fast=hw;seen=cpus;checked=ok;failed=err;
}

using ccdigest_state_t=SHA512_CTX *;
static void init(SHA512_CTX *ctx) {assert(!pin && SHA384_Init(ctx));}
static void update(SHA512_CTX *ctx,const void *p,size_t n) {assert(!pin && SHA384_Update(ctx,p,n));}
static void finish(uint8_t *digest,SHA512_CTX *ctx) {assert(!pin && SHA384_Final(digest,ctx));}
extern "C" void nx769j_manifest_sha512_compress(ccdigest_state_t ctx,size_t blocks,const void *p) {
    assert(pin && !irq && !masked && cpu<8 && blocks==128 && isar==(2<<12));
    ++calls;
    assert(SHA384_Update(ctx,p,blocks*128-(calls==bad)));
}
struct SHA384_CTX {SHA512_CTX ctx[1];};
#define SHA384_Init(c) init((c)->ctx)
#define SHA384_Update(c,p,n) update((c)->ctx,p,n)
#define SHA384_Final(d,c) finish(d,(c)->ctx)
#define CCSHA512_STATE_SIZE 64
#define CCSHA512_BLOCK_SIZE 128
#define CCSHA384_OUTPUT_SIZE 48
#define CC_IMPL_SHA384_VNG_ARM 42
struct ccdigest_info {
    size_t output_size, state_size, block_size, oid_size;
    const void *oid, *initial_state;
    void (*compress)(ccdigest_state_t,size_t,const void *);
    void *final;
    int impl;
};
static ccdigest_info base={48,64,128,0,nullptr,nullptr,nullptr,nullptr,41};
static void feed(const ccdigest_info *di, SHA512_CTX *ctx,size_t n,const void *p) {
    assert(di!=&base && !base.compress && di->impl==42 && n==16384);
    di->compress(ctx,n/di->block_size,p);
}
static struct {const ccdigest_info *ccsha384_di; decltype(feed) *ccdigest_update_fn;}
    funcs={&base,feed}, *g_crypto_funcs=&funcs;
static uint8_t *envelopes[2];
static constexpr size_t header=544;
static const char *nxRootUuidString[]={"OS", "SystemOS"};
static struct {size_t block_count;} views[2];
static unsigned authorized=3;
static dev_t nx769j_resident_device(unsigned i) {return i+17;}
static int native_verified_block_root_authorized(dev_t d) {
    return (d==17 && (authorized&1)) || (d==18 && authorized==3);
}
#define NX769J_MANIFEST_SHA384 1
'''

CASES = r'''
int main() {
    uint8_t digest[48], expected[48];
    std::vector<uint8_t> data(79872544+31);
    for(size_t i=0;i<data.size();++i) data[i]=(uint8_t)(i*17+i/273);
    envelopes[0]=data.data();envelopes[1]=data.data()+31;
    auto run=[&](unsigned vol,size_t n,unsigned hw,unsigned count,unsigned cpus,unsigned ok,unsigned err) {
        calls=0;
        assert(n>=header && !(n%32));
        views[vol].block_count=(n-header)/32;
        assert(native_verified_block_manifest_sha384(17+vol,nxRootUuidString[vol],digest));
        assert(!pin && calls==count && fast==hw && seen==cpus && checked==ok && failed==err);
        assert(SHA384(envelopes[vol],n,expected) && !memcmp(digest,expected,sizeof(digest)));
        assert(!base.compress && base.impl==41);
    };
    assert(!native_verified_block_manifest_sha384(17,"OS",nullptr));
    assert(!native_verified_block_manifest_sha384(17,nullptr,digest));
    assert(!native_verified_block_manifest_sha384(17,"SystemOS",digest));
    assert(!native_verified_block_manifest_sha384(18,"OS",digest));
    assert(!native_verified_block_manifest_sha384(19,"SystemOS",digest));
    authorized=1;
    assert(!native_verified_block_manifest_sha384(18,"SystemOS",digest));
    authorized=0;
    assert(!native_verified_block_manifest_sha384(17,"OS",digest));
    authorized=3;
    run(0,544,0,0,0,0,0);
    run(1,16384,1,1,1,1,0);
    run(0,79872544,1,4875,1,1,0);
    cpu=1;second=6;run(1,47055392,1,2872,66,66,0);
    cpu=0;second=3;bad=2;run(0,65536,0,2,9,1,8);
    bad=1;cpu=0;run(0,65536,0,1,1,0,1);
    bad=0;noext=1;cpu=0;run(1,65536,0,1,9,1,0);
    noext=0;isar=2<<12;cpu=second=0;
#define FALLBACK(var,value,restore,mask) do {var=value;run(0,32768,0,0,mask,0,0);var=restore;} while(0)
    FALLBACK(off,true,false,0);FALLBACK(irq,true,false,0);FALLBACK(masked,true,false,0);
    FALLBACK(cpu,8,0,0);FALLBACK(el,8,4,1);
    FALLBACK(isar,1<<12,2<<12,1);FALLBACK(isar,3<<12,2<<12,1);
    FALLBACK(cpacr,0,3<<20,1);FALLBACK(cpacr,2<<20,3<<20,1);
    FALLBACK(pfr,15<<16,0,1);FALLBACK(pfr,15<<20,0,1);
    FALLBACK(base.output_size,64,48,0);FALLBACK(base.block_size,64,128,0);
    FALLBACK(base.state_size,32,64,0);
    for(unsigned i=0;i<8;++i) {
        cpu=second=i;run(1,65536+32*i,1,4,1u<<i,1u<<i,0);
    }
}
'''


HELPER_HOST = r'''
#include <atomic>
#include <thread>
using thread_t=void *;
using Job=int (*)(void *,uint32_t,uint32_t);
static thread_local uint64_t midr=0x410fd801,mpidr=0x81000000;
static thread_local bool peer;
static bool can_wait=true;
static int pid=1,boot=1;
static thread_t current_thread() {assert(!pin);return &pin;}
static int proc_selfpid() {assert(!pin);return pid;}
static int ml_get_boot_cpu_number() {return boot;}
extern "C" {
unsigned processor_count=7;
uint32_t processor_avail_count=7;
volatile uint32_t armcpu_boot_mpidr=0x81000200;
bool waitq_wait_possible(thread_t th) {assert(th==&pin && !pin);return can_wait;}
#ifdef REAL_POOL
void start_pool(unsigned);
void stop_pool();
int real_pool(uint32_t,Job,void *);
#endif
}
enum Mode {Serial,Early,Prefix,Late,HelperOnly,InvalidCore,Observer,Unavailable,Migration,
           LostFeature,BadHelper,BadCaller,BadJoint,Rejected,WrongWorker,WrongItem,Real};
static Mode mode;
static std::atomic<bool> local_ready,peer_ready;
static std::atomic<unsigned> peer_calls;
static unsigned submissions;
static const char *owner,*reason;
static int origin,helper;
static void IOLog(const char *,unsigned vol,int from,int to,unsigned,unsigned,unsigned,unsigned,
                  const char *who,const char *why) {
    assert(!pin && !peer && vol<2);owner=who;reason=why;origin=from;helper=to;
}
// Force the peer to win during the first prefix, with preemption restored.
static void first_update() {
    if(mode!=Prefix && mode!=BadJoint) return;
    assert(!pin);
    if(peer) peer_ready=true;
    else {local_ready=true;while(!peer_ready)std::this_thread::yield();}
}
struct Dispatch {Job fn;void *arg;};
static int invoke(void *p,uint32_t item,uint32_t worker) {
    Dispatch *d=(Dispatch *)p;
    if(!worker)return d->fn(d->arg,item,worker);
    assert(!pin);
    peer=true;calls=0;
    cpu=mode==HelperOnly?6:2;
    second=mode==Migration || mode==LostFeature ? 4:cpu;
    midr=mode==InvalidCore?0x410fd801:cpu==6?0x410fd821:0x410fd811;
    mpidr=mode==Observer?0x81000100:0x81000000|((cpu+1)<<8);
    irq=mode==Unavailable;bad=mode==BadHelper;noext=mode==LostFeature;
    const int result=d->fn(d->arg,item,worker);
    assert(!pin);peer_calls+=calls;
    return result;
}
extern "C" int nx769j_boot_parallel(uint32_t n,Job fn,void *arg) {
    assert(n==2 && !pin && !irq && !masked && !off && pid==1 && can_wait && !peer);
    ++submissions;
    Dispatch d={fn,arg};
    if(mode==Serial || mode==BadCaller) return fn(arg,0,0)||fn(arg,1,0);
    if(mode==WrongWorker) return fn(arg,0,2);
    if(mode==WrongItem) return fn(arg,2,0);
#ifdef REAL_POOL
    if(mode==Real)return real_pool(n,invoke,&d);
#endif
    if(mode==Late)assert(!fn(arg,0,0));
    std::thread work([&] {
        if(mode==Prefix || mode==BadJoint)while(!local_ready)std::this_thread::yield();
        unsigned i=mode==Late || mode==Prefix || mode==BadJoint;
        assert(!invoke(&d,i,1));
        if(mode==HelperOnly || mode==InvalidCore)assert(!invoke(&d,1,1));
    });
    if(mode==Prefix || mode==BadJoint)assert(!fn(arg,0,0));
    work.join();
    if(mode!=Late && mode!=Prefix && mode!=BadJoint && mode!=HelperOnly && mode!=InvalidCore)
        assert(!fn(arg,1,0));
    return mode==Rejected;
}
'''

HELPER_CASES = r'''
int main() {
    constexpr size_t lengths[]={79872544,47055392};
    std::vector<uint8_t> data(lengths[0]+31);
    for(size_t i=0;i<data.size();++i)data[i]=(uint8_t)(i*17+i/273);
    uint8_t digest[48], expected[2][48];
    for(unsigned i=0;i<2;++i) {
        envelopes[i]=data.data()+31*i;views[i].block_count=(lengths[i]-header)/32;
        assert(SHA384(envelopes[i],lengths[i],expected[i]));
    }
    unsigned cases=0;
    auto run=[&](Mode selected,unsigned vol,const char *who,const char *why,bool pool=true) {
        mode=selected;calls=submissions=0;peer_calls=0;
        local_ready=false;peer_ready=false;owner=reason=nullptr;
        bad=mode==BadCaller || mode==BadJoint;
        int start=(int)cpu;
        assert(native_verified_block_manifest_sha384(17+vol,nxRootUuidString[vol],digest));
        assert(!memcmp(digest,expected[vol],48) && !pin && !peer);
        assert(owner && reason && submissions==unsigned(pool));
        if(who)assert(strcmp(owner,who)==0 && strcmp(reason,why)==0);
        assert(fast==unsigned(strcmp(owner,"provider")!=0));
        if(!strcmp(owner,"helper")) {
            assert(origin==start && helper>0 && calls<=1 && peer_calls==lengths[vol]/16384);
            assert(!failed && checked==seen && (seen & (1u<<helper)));
        }
        // Even with a forced race only the first 16 KiB can be duplicated.
        assert(peer_calls+calls<=1+lengths[vol]/16384);
        ++cases;
    };
    authorized=0;
    assert(!native_verified_block_manifest_sha384(17,"OS",digest));
    authorized=3;
    assert(!native_verified_block_manifest_sha384(18,"OS",digest) && !submissions);
    run(Serial,0,"caller","no-helper");assert(calls==4875 && !peer_calls);
    run(Early,0,"helper","early");assert(!calls && helper==2);
    run(Prefix,1,"helper","prefix");assert(calls==1);
    run(Late,1,"caller","late");assert(!peer_calls);
    run(HelperOnly,1,"helper","early");assert(helper==6);
    run(InvalidCore,1,"caller","helper-cpu");
    run(Observer,1,"caller","helper-cpu");
    run(Unavailable,1,"caller","helper-context");
    run(Migration,1,"helper","early");assert(seen==0x14);
    run(LostFeature,1,"provider","helper-check");
    run(BadHelper,1,"provider","helper-check");assert(failed==4);
    run(BadCaller,1,"provider","caller-check");assert(failed==1);
    run(BadJoint,1,"provider","caller-check");assert(failed&1);
    run(Rejected,1,"provider","pool");
    run(WrongWorker,1,"provider","pool");run(WrongItem,1,"provider","pool");
    pid=2;run(Serial,1,"caller","caller-state",false);pid=1;
    can_wait=false;run(Serial,1,"caller","caller-state",false);can_wait=true;
    processor_avail_count=6;run(Serial,1,"caller","topology",false);processor_avail_count=7;
    boot=0;run(Serial,1,"caller","topology",false);boot=1;
    armcpu_boot_mpidr=0x81000100;run(Serial,1,"caller","topology",false);armcpu_boot_mpidr=0x81000200;
    cpu=second=2;midr=0x410fd811;mpidr=0x81000300;run(Serial,1,"caller","caller-cpu",false);
    cpu=second=0;midr=0x410fd801;mpidr=0x81000000;
    irq=true;run(Serial,1,"provider","context",false);irq=false;
    masked=true;run(Serial,1,"provider","context",false);masked=false;
    off=true;run(Serial,1,"provider","context",false);off=false;
    // A fresh request with the same identity must re-read the entire envelope.
    data[lengths[0]-2]^=1;
    assert(SHA384(envelopes[0],lengths[0],expected[0]));
    run(Prefix,0,"helper","prefix");
#ifdef REAL_POOL
    start_pool(5);
    for(unsigned i=0;i<4;++i) {
        run(Real,i&1,nullptr,nullptr);
        assert(fast && !failed);
        printf("pool cpu=%d/%d owner=%s reason=%s caller=%u peer=%u\n",
               origin,helper,owner,reason,calls,peer_calls.load());
    }
    stop_pool();
#endif
    printf("PASS manifest scheduling cases=%u\n",cases);
}
'''


# Reuse the resident SHA2 probe's UART, identity map and semihost exit.
# Run the archive instructions with each possible offset mod 32. The
# production caller uses the registered provider for final padding.
PROBE = SHA['PROBE'].split('    compress_fn compress=')[0]
PROBE = PROBE.replace('uint32_t *, unsigned long', 'uint64_t *, unsigned long')
PROBE = PROBE.replace('[16384+64+32]', '[16384+128+32]') + r'''
    compress_fn compress=(compress_fn)0x40800400;
    const uint64_t *init=(const uint64_t *)0x40900000;
    const uint8_t *p=(const uint8_t *)(init+8);
    for (unsigned i=0;i<512;i++) simd[i]=(uint8_t)(i*91+i/16);
    for (unsigned t=0;t<66;t++) {
        uint64_t h[8] __attribute__((aligned(16)));
        for (unsigned i=0;i<8;i++) h[i]=init[i];
        unsigned count=((const uint32_t *)p)[0], tail=((const uint32_t *)p)[1];
        uint8_t *input=work+(t%32);
        p+=8;
        if (tail>16384+128 || !tail || tail%128) quit("invalid vector\n",3);
        __asm__ volatile("@LOAD@" :: "r"(simd) : "memory");
        compress(h,0,input);
        if (count) {
            for (unsigned i=0;i<16384;i++) input[i]=p[i];
            for (unsigned i=0;i<count;i++) compress(h,128,input);
            p+=16384;
        }
        for (unsigned i=0;i<tail;i++) input[i]=p[i];
        p+=tail;
        compress(h,tail/128,input);
        __asm__ volatile("@SAVE@" :: "r"(saved) : "memory");
        for (unsigned i=0;i<512;i++) if (simd[i]!=saved[i]) quit("SIMD mismatch\n",1);
        for (unsigned i=0;i<48;i++) if (((uint8_t *)h)[i^7]!=*p++) quit("digest mismatch\n",2);
    }
    quit("PASS 66 SHA-384 digests and 32 SIMD registers\n",0);
}
__attribute__((naked)) void _start(void) {
    __asm__ volatile("mov x0, #0x42000000; mov sp,x0; b test");
}
'''


def vectors(initial):
    records = bytearray(initial)
    sizes = [0, 1, 111, 112, 127, 128, 129, 544, 16383, 16384, 32768]
    sizes += [16384 + i * 131 for i in range(64 - len(sizes))]
    for i, n in enumerate(sizes + [79872544, 47055392]):
        chunk = hashlib.shake_256(bytes([i])).digest(16384)
        count, rest = divmod(n, len(chunk))
        digest = hashlib.sha384()
        for _ in range(count):
            digest.update(chunk)
        digest.update(chunk[:rest])
        tail = chunk[:rest] + b'\x80' + bytes((-rest-17) % 128) + struct.pack('>QQ', 0, n * 8)
        records += struct.pack('<II', count, len(tail)) + (chunk if count else b'') + tail + digest.digest()
    return records


class RootManifestTests(unittest.TestCase):
    def test_helper_selection(self):
        select = BUILD['manifest_helper_enabled']
        env = dict(NX769J_MANIFEST_HELPER='1', NX769J_MANIFEST_SHA384='1', NX769J_CS_POOL='1',
                   XNU_RESIDENT_IO='1', UNIXNU_IPSW_BUILD='24A446')
        self.assertFalse(select({}, 'arm64e', '27.0'))
        self.assertFalse(select(dict(env, NX769J_MANIFEST_HELPER='0'), 'arm64e', '27.0'))
        self.assertTrue(select(env, 'arm64e', '27.0'))
        for flag in env:
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                select({**env, flag: 'wrong'}, 'arm64e', '27.0')
        for arch, ios in [('arm64', '27.0'), ('arm64e', '26.0')]:
            with self.assertRaises(ValueError):
                select(env, arch, ios)

    def test_selection(self):
        select = BUILD['manifest_sha384_enabled']
        env = dict(NX769J_MANIFEST_SHA384='1', XNU_RESIDENT_IO='1', UNIXNU_IPSW_BUILD='24A446')
        self.assertFalse(select({}, 'arm64e', '27.0'))
        self.assertTrue(select(env, 'arm64e', '27.0'))
        for flag in env:
            with self.assertRaises(ValueError):
                select({**env, flag: 'wrong'}, 'arm64e', '27.0')
        for arch, ios in [('arm64', '27.0'), ('arm64e', '26.0')]:
            with self.assertRaises(ValueError):
                select(env, arch, ios)

    @unittest.skipUnless(CXX, 'requires C++ and OpenSSL')
    def test_full_envelopes_migration_and_fallback(self):
        self.replay(False)

    @unittest.skipUnless(CXX, 'requires C++ and OpenSSL')
    def test_helper_takeover_and_fallback(self):
        self.replay(True)

    def replay(self, helper):
        # Only the privileged register reads, provider, scheduler and log are modelled.
        body = '\n'.join(row for row in ADAPTER.read_text().splitlines()
                         if not row.startswith(('#include', '#pragma')) and '"=r"(' not in row)
        body = body.replace('uint64_t el, isar, cpacr, pfr;', '')
        body = body.replace('uint64_t midr, mpidr;', '')
        root = RESIDENT.read_text()
        call = root[root.index('extern "C" int native_verified_block_manifest_sha384('):root.index('static int payload(')]
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'manifest'
            options = shlex.split(os.getenv('CXXFLAGS', ''))
            extra = []
            if helper:
                options.extend(['-DNX769J_MANIFEST_HELPER=1', '-pthread'])
                reference = Path(os.getenv('NX769J_REFERENCE', ROOT / '3rds/nx789j-hakios-ios26'))
                if reference.is_dir():
                    pool = runpy.run_path(str(ROOT / 'scripts/test_nx769j_root_verify_pair.py'))
                    code = pool['scheduler'](Path(temp))
                    obj = Path(temp) / 'pool.o'
                    subprocess.run([os.getenv('CC', 'cc'), '-std=gnu11', '-O2', *options,
                                    '-UNDEBUG', '-x', 'c', '-', '-c', '-o', obj],
                                   input=code, text=True, check=True)
                    options.append('-DREAL_POOL')
                    extra.extend(['-x', 'none', obj])
            host = HOST + (HELPER_HOST if helper else '')
            cases = HELPER_CASES if helper else CASES
            subprocess.run([CXX, '-std=c++20', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-Wno-deprecated-declarations', *options,
                            '-UNDEBUG', '-x', 'c++', '-', *extra, '-lcrypto', '-o', exe],
                           input=host + body + '\n' + call + cases, text=True, check=True)
            subprocess.run([exe], check=True, timeout=30)

    @unittest.skipUnless(OBJECTS, 'set NX769J_MANIFEST_OBJECTS for the arm64e replay')
    def test_arm64e_object(self):
        here = Path(OBJECTS)
        code = SHA['section'](here / 'Nx769jManifestSha384.o', b'__text')
        initial = SHA['section'](here / 'ccsha384_initial_state.o', b'__const')
        table = SHA['section'](here / 'ccsha512_K.o', b'__const')
        self.assertEqual((len(initial), len(table)), (64, 640))
        # Place _ccsha512_K at offset 0 of the page containing ADRP.
        # PAGE21 and PAGEOFF12 then need no edits to the actual machine code.
        self.assertEqual(struct.unpack_from('<5I', code),
                         (0xd503245f, 0x90000003, 0xb5000041, 0xd65f03c0, 0x91000063))
        program = PROBE
        for marker, op in [('@LOAD@', 'ldp'), ('@SAVE@', 'stp')]:
            program = program.replace(marker, '.arch_extension fp; ' + '; '.join(
                f'{op} q{i},q{i+1},[%0,#{i*16}]' for i in range(0, 32, 2)))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'probe.c').write_text(program)
            (root / 'code.bin').write_bytes(table.ljust(1024, b'\0') + code)
            (root / 'vectors.bin').write_bytes(vectors(initial))
            subprocess.run([SHA['CC'], '--target=aarch64-none-elf', '-O2', '-ffreestanding', '-fno-builtin',
                            '-mgeneral-regs-only', '-fno-stack-protector', '-nostdlib', '-Wall', '-Werror',
                            '-Wl,-Ttext,0x40400000', '-Wl,-e,_start', 'probe.c', '-o', 'probe.elf'],
                           cwd=root, check=True, timeout=30)
            result = subprocess.run([SHA['QEMU'], '-machine', 'virt', '-cpu', 'max', '-m', '128M',
                                     '-display', 'none', '-monitor', 'none', '-nic', 'none', '-serial', 'stdio',
                                     '-semihosting-config', 'enable=on,target=native',
                                     '-device', 'loader,file=probe.elf,cpu-num=0',
                                     '-device', 'loader,file=code.bin,addr=0x40800000,force-raw=on',
                                     '-device', 'loader,file=vectors.bin,addr=0x40900000,force-raw=on'],
                                    cwd=root, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertIn(b'PASS 66 SHA-384 digests and 32 SIMD registers', result.stdout)
            print('kernel object', hashlib.sha256(code).hexdigest(), result.stdout.decode().strip())


if __name__ == '__main__':
    unittest.main()
