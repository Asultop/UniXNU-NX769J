"""Check the actual resident compression object and the two guarded callers.

NX769J_SHA2_OBJECTS is a directory containing Nx769jResidentSha2.o from
libShengUfs and ccsha256_initial_state.o from the 24A446 osfmk objects.
NX769J_SHA2_XNU selects a prepared XNU after cs-pipeline and before sha2.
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
GUEST = runpy.run_path(str(ROOT / 'scripts/test_nx769j_native_loader.py'))
CC = str(GUEST['LLVM'] / 'clang.exe') if os.name == 'nt' else shutil.which('clang')
QEMU = shutil.which('qemu-system-aarch64') or str(GUEST['QEMU'])
PATCH = ROOT / 'patches/xnu-12377/nx769j-resident-sha2.patch'
ADAPTER = ROOT / 'package/storage/Nx769jResidentSha2.inc'

MODEL = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <openssl/sha.h>
typedef SHA256_CTX native_ctx;
static void init(void *ctx) { assert(SHA256_Init(ctx)); }
static void update(void *ctx,const void *p,size_t n) { assert(SHA256_Update(ctx,p,n)); }
static void finish(uint8_t *out,void *ctx) { assert(SHA256_Final(out,ctx)); }
typedef struct { native_ctx ctx[1]; } test_ctx;
#define SHA256_CTX test_ctx
#define SHA256_Init(c) init((c)->ctx)
#define SHA256_Update(c,p,n) update((c)->ctx,p,n)
#define SHA256_Final(d,c) finish(d,(c)->ctx)
#define os_atomic_inc(p,m) (++*(p))
#define os_atomic_load(p,m) (*(p))
#define os_atomic_or(p,v,m) (*(p)|=(v))
#define CCSHA256_OUTPUT_SIZE 32
#define CCSHA256_STATE_SIZE 32
#define CCSHA256_BLOCK_SIZE 64
#define CC_IMPL_SHA256_VNG_ARM 2
typedef native_ctx *ccdigest_state_t;
struct ccdigest_info {
    size_t output_size,state_size,block_size,oid_size;
    void *oid,*initial_state;
    void (*compress)(ccdigest_state_t,size_t,const void *);
    void *final;
    int impl;
};
static int bad, calls, pinned, cpu, off, irq, noints;
static uint64_t el=4,isar=1<<12,cpacr=3<<20,pfr=0;
#define preemption_enabled() (!off && !pinned)
#define ml_get_interrupts_enabled() (!noints)
#define ml_at_interrupt_context() irq
#define disable_preemption() assert(!pinned++)
#define enable_preemption() assert(pinned--==1)
static int cpu_number(void) { assert(pinned); return cpu; }
void nx769j_sha256_compress(ccdigest_state_t c,size_t blocks,const void *data) {
    assert(pinned && (blocks==64 || blocks==256));
    ++calls;
    update(c,data,64*blocks-bad);
}
static struct ccdigest_info base={.state_size=32,.output_size=32,.block_size=64};
static void feed(const struct ccdigest_info *di,native_ctx *ctx,size_t n,const void *data) {
    assert(di != &base && di->compress==nx769j_sha256_compress);
    assert(di->impl==CC_IMPL_SHA256_VNG_ARM && !(n%di->block_size));
    di->compress(ctx,n/di->block_size,data);
}
static struct { struct ccdigest_info *ccsha256_di; typeof(feed) *ccdigest_update_fn; }
    funcs={&base,feed}, *g_crypto_funcs=&funcs;
'''

GATES = r'''
int main(void) {
    uint8_t data[16384], out[32], expected[32];
    for(unsigned i=0;i<sizeof(data);i++) data[i]=i*39+i/32;
#define FALLBACK(expr,reset) do { expr; assert(!nx769j_try_sha256(data,4096,out) && !pinned); reset; } while(0)
    FALLBACK(cpu=-1,cpu=0); FALLBACK(cpu=8,cpu=0);
    FALLBACK(el=8,el=4); FALLBACK(isar=0,isar=4096); FALLBACK(isar=3<<12,isar=4096);
    FALLBACK(cpacr=0,cpacr=1<<20); FALLBACK(cpacr=2<<20,cpacr=1<<20);
    FALLBACK(pfr=15<<16,pfr=0); FALLBACK(pfr=15<<20,pfr=0);
    FALLBACK(off=1,off=0); FALLBACK(irq=1,irq=0); FALLBACK(noints=1,noints=0);
    FALLBACK(base.state_size=33,base.state_size=32);
    FALLBACK(base.output_size=16,base.output_size=32);
    FALLBACK(base.block_size=128,base.block_size=64);
    for (unsigned n=0;n<=16384;n++) if(n!=4096 && n!=16384) assert(!nx769j_try_sha256(data,n,out));
    assert(!calls && !nx_sha2_pass && !pinned);
    cpu=7; bad=1;
    assert(!nx769j_try_sha256(data,4096,out) && nx_sha2_failed==128 && !pinned);
    bad=0;
    assert(!nx769j_try_sha256(data,4096,out) && calls==1);
    for (cpu=0;cpu<8;cpu++) for(int round=0;round<2;round++){
        isar=(1+round)<<12;
        for (unsigned n=4096;n<=16384;n*=4) {
            if (cpu==7 && n==4096) continue;
            assert(nx769j_try_sha256(data,n,out) && !pinned);
            assert(SHA256(data,n,expected) && !memcmp(out,expected,32));
        }
    }
    assert(calls==31 && nx_sha2_pass==0xff7f && nx_sha2_failed==128 && !base.compress);
    nx769j_sha2_report();
}
'''


def section(path, name):
    obj = path.read_bytes()
    magic, cpu, subtype, kind, commands = struct.unpack_from('<5I', obj)
    if (magic, cpu, subtype & 255, kind) != (0xfeedfacf, 0x100000c, 2, 1):
        raise ValueError('Expected an arm64e object')
    pos = 32
    for _ in range(commands):
        cmd, size = struct.unpack_from('<II', obj, pos)
        if cmd == 0x19:
            for i in range(struct.unpack_from('<I', obj, pos + 64)[0]):
                start = pos + 72 + i * 80
                if obj[start:start+16].rstrip(b'\0') == name:
                    addr, count, at = struct.unpack_from('<QQI', obj, start + 32)
                    if addr or at + count > len(obj):
                        raise ValueError('Section does not start at zero or is truncated')
                    return obj[at:at+count]
        pos += size
    raise ValueError('Missing section')


PROBE = r'''
#include <stdint.h>
static __attribute__((noreturn)) void quit(const char *text, unsigned code) {
    while (*text) *(volatile uint32_t *)0x09000000 = *text++;
    const uint64_t args[2] = {0x20026, code};
    register uint64_t op __asm__("x0")=0x20;
    register const uint64_t *p __asm__("x1")=args;
    __asm__ volatile("hlt #0xf000" : "+r"(op) : "r"(p) : "memory");
    for (;;) __asm__ volatile("wfe");
}
typedef void (*compress_fn)(uint32_t *, unsigned long, const void *);
static uint8_t simd[512] __attribute__((aligned(16)));
static uint8_t saved[512] __attribute__((aligned(16)));
static uint8_t work[16384+64+32] __attribute__((aligned(16)));
// With translation off, RAM behaves as Device memory and rejects
// the unaligned inputs. Keep the UART in the Device block.
static volatile uint64_t l1[512] __attribute__((aligned(4096)));
static __attribute__((used,noreturn)) void test(void) {
    uint64_t cpacr;
    __asm__ volatile("mrs %0, CPACR_EL1" : "=r"(cpacr));
    __asm__ volatile("msr CPACR_EL1, %0; isb" :: "r"(cpacr | (3u<<20)) : "memory");
    l1[0]=0x401;
    l1[1]=0x40000405;
    uint64_t control;
    __asm__ volatile("mrs %0,sctlr_el1" : "=r"(control));
    __asm__ volatile("dsb sy; msr ttbr0_el1,%0; msr tcr_el1,%1; msr mair_el1,%2; isb;"
                     "tlbi vmalle1; dsb sy; isb; msr sctlr_el1,%3; isb"
                     :: "r"(l1), "r"(0x200800019ull), "r"(0x4400ull), "r"(control | 1) : "memory");
    compress_fn compress=(compress_fn)0x40800100;
    const uint32_t *init=(const uint32_t *)0x40900000;
    const uint8_t *p=(const uint8_t *)(init+8);
    for (unsigned i=0; i<512; i++) simd[i]=(uint8_t)(i*91+i/16);
    for (unsigned t=0; t<64; t++) {
        uint32_t h[8] __attribute__((aligned(16)));
        for (unsigned i=0; i<8; i++) h[i]=init[i];
        unsigned n=t<32 ? 4096 : 16384;
        uint8_t *input=work+(t%32);
        for (unsigned i=0; i<n+64; i++) input[i]=p[i];
        p+=n+64;
        __asm__ volatile("@LOAD@" :: "r"(simd) : "memory");
        compress(h,0,input);
        compress(h,n/64,input);
        compress(h,1,input+n);
        __asm__ volatile("@SAVE@" :: "r"(saved) : "memory");
        for (unsigned i=0; i<512; i++) if (simd[i]!=saved[i]) quit("SIMD mismatch\n",1);
        for (unsigned i=0; i<32; i++) if (((uint8_t *)h)[i^3]!=*p++) quit("digest mismatch\n",2);
    }
    quit("PASS 64 digests and 32 SIMD registers\n",0);
}
__attribute__((naked)) void _start(void) {
    __asm__ volatile("mov x0, #0x42000000; mov sp,x0; b test");
}
'''


class ResidentSha2(unittest.TestCase):
    @unittest.skipUnless(shutil.which('cc'), 'requires CC and OpenSSL')
    def test_cpu_gates(self):
        src = '\n'.join(row for row in ADAPTER.read_text().splitlines() if not row.startswith('#include'))
        for name in ['el', 'isar', 'cpacr', 'pfr']:
            line, = [v for v in src.splitlines() if f'"=r"({name})' in v]
            src = src.replace(line, '')
        src = src.replace('uint64_t el, isar, cpacr, pfr;', '')
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'cpu'
            subprocess.run(['cc', '-std=gnu11', '-Wall', '-Werror', '-Wno-deprecated-declarations',
                            *shlex.split(os.getenv('CFLAGS','')), '-x', 'c', '-', '-lcrypto', '-o', exe],
                           input=MODEL+src+GATES, text=True, check=True)
            subprocess.run([exe], check=True)

    @unittest.skipUnless(os.getenv('NX769J_SHA2_XNU'), 'requires an XNU tree with the PID 1 pipeline')
    def test_pipeline(self):
        harness = runpy.run_path(str(ROOT / 'scripts/test_nx769j_cs_pipeline.py'))
        tree = Path(os.environ['NX769J_SHA2_XNU'])
        unit = harness['UBC']
        src = (tree/unit).read_text()
        header = (tree/'osfmk/kern/cs_blobs.h').read_text()
        dyld = os.getenv('NX769J_VERIFY_DYLD')
        real = harness['V']['dyld_input'](dyld) if dyld else []
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            (tmp/unit).parent.mkdir(parents=True)
            (tmp/unit).write_text(src)
            subprocess.run(['git','apply','--whitespace=error',str(PATCH)], cwd=tmp, check=True)
            patched = (tmp/unit).read_text()
            # Use the existing coverage observer for each digest. The
            # CPU gate and object tests check both sides of this stub.
            patched = patched.replace('#include "Nx769jResidentSha2.inc"', r'''
static const struct cs_hash *const selected=&md;
#define cs_hash_sha256 (*selected)
static atomic_uint accelerated;
static int nx769j_try_sha256(const void *data, size_t n, uint8_t *digest) {
    union cs_hash_union ctx;
    assert(n==4096 || n==16384);
    if (!(atomic_fetch_add(&accelerated,1)%11)) return 0;
    md.cs_init(&ctx); md.cs_update(&ctx,data,n); md.cs_final(digest,&ctx);
    return 1;
}
''')
            original = harness['run'](tmp, 'pipeline', src, header, real)
            out = tmp / 'after'
            out.mkdir()
            flags = os.environ.get('CFLAGS', '')+' -DCRYPTO_SHA2=1 -DNX769J_RESIDENT_SHA2=1'
            from unittest.mock import patch
            with patch.dict(os.environ, CFLAGS=flags):
                actual = harness['run'](out,'pipeline',patched,header,real)
            self.assertEqual(original, actual)

    def test_selection(self):
        series = (PATCH.parent / 'series').read_text().splitlines()
        self.assertEqual(series.count(PATCH.name), 1)
        self.assertLess(series.index('nx769j-resident-cs-pipeline.patch'), series.index(PATCH.name))
        self.assertIn('cache && md == &cs_hash_sha256', PATCH.read_text())
        src = (ROOT / 'package/storage/Nx769jResidentRoot.cpp').read_text()
        self.assertIn('vr_verify_block(&views[index],first+j,scratch+j*4096,4096,&crypto)', src)
        self.assertIn('vr_open(data,size,verified_root_key,1,&vr_xnu_crypto', src)

    @unittest.skipUnless(os.getenv('NX769J_SHA2_OBJECTS') and CC and Path(QEMU).is_file(),
                         'requires the two osfmk objects, Clang and AArch64 QEMU')
    def test_kernel_object(self):
        obj = Path(os.environ['NX769J_SHA2_OBJECTS'])
        machine = section(obj / 'Nx769jResidentSha2.o', b'__text')
        # The only two relocations refer to K256 at zero. Both encoded
        # immediates stay zero when loading __text on a 4 KiB boundary.
        self.assertLess(len(machine), 4096)
        self.assertEqual(struct.unpack_from('<5I', machine, 256),
                         (0xd503245f, 0x90000003, 0xb5000041, 0xd65f03c0, 0x91000063))
        vectors = bytearray(section(obj / 'ccsha256_initial_state.o', b'__const'))
        self.assertEqual(len(vectors), 32)
        for n in (4096, 16384):
            for idx in range(32):
                data = hashlib.shake_256(bytes([idx])).digest(n) if idx else bytes(n)
                vectors += data + b'\x80' + bytes(55) + struct.pack('>Q', n*8) + hashlib.sha256(data).digest()
        # Only the test harness uses the raw compressor ABI. The kernel
        # uses the registered provider for padding and finalization.
        def transfers(op):
            return '.arch_extension fp; ' + '; '.join(
                f'{op} q{i},q{i+1},[%0,#{i*16}]' for i in range(0, 32, 2))
        with tempfile.TemporaryDirectory() as temp:
            here = Path(temp)
            (here/'probe.c').write_text(PROBE.replace('@LOAD@', transfers('ldp')).replace('@SAVE@', transfers('stp')))
            (here/'code.bin').write_bytes(machine)
            (here/'vectors.bin').write_bytes(vectors)
            subprocess.run([CC, '--target=aarch64-none-elf', '-O2', '-ffreestanding', '-fno-builtin',
                            '-mgeneral-regs-only', '-fno-stack-protector', '-nostdlib', '-Wall', '-Werror',
                            '-Wl,-Ttext,0x40400000', '-Wl,-e,_start', 'probe.c', '-o', 'probe.elf'],
                           cwd=here, check=True, timeout=30)
            result = subprocess.run([QEMU, '-machine', 'virt', '-cpu', 'cortex-a72', '-m', '128M',
                                     '-display', 'none', '-monitor', 'none', '-nic', 'none', '-serial', 'stdio',
                                     '-semihosting-config', 'enable=on,target=native',
                                     '-device', 'loader,file=probe.elf,cpu-num=0',
                                     '-device', 'loader,file=code.bin,addr=0x40800000,force-raw=on',
                                     '-device', 'loader,file=vectors.bin,addr=0x40900000,force-raw=on'],
                                    cwd=here, capture_output=True, timeout=25)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertIn(b'PASS 64 digests and 32 SIMD registers', result.stdout)
            print('kernel object', hashlib.sha256(machine).hexdigest(), result.stdout.decode().strip())


if __name__ == '__main__':
    unittest.main()
