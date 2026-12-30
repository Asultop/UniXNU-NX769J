"""Exercise the real AArch64 loader CRC paths in an isolated QEMU guest.

Set NX769J_TEST_LOADER_XNUP to R328's candidate/NX769J.XNUP to add the
complete payload and adjacent inputs/ResidentBinding.h to the synthetic run.
Only the guest copy is modified. No firmware volumes or devices are opened.
"""
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest
import zlib


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'firmware/xnup'
TOOLS = runpy.run_path(str(ROOT / 'scripts/test_nx769j_native_loader.py'))
XNUP = runpy.run_path(str(ROOT / 'scripts/build-nx769j-xnup.py'))
QEMU = shutil.which('qemu-system-aarch64') or str(TOOLS['QEMU'])
CLANG = str(TOOLS['LLVM'] / 'clang.exe') if os.name == 'nt' else shutil.which('clang')
R328 = 'fee8db19ca20a8718117466c481bbd780d8439b6da2bb38305508590e8890914'
BINDING = '963683df8845b6673e1cb7746565d57e61fb0dd83117afee24b23334fad05a9f'
NAMES = ('ramdisk', 'trustcache', 'devicetree', 'gpuaddon', 'kernel', 'cmdline', 'driver-pack', 'adsp-pair')


def binding(blob, header=None):
    rows = XNUP['parse'](blob)['entries']
    if tuple(r['name'] for r in rows) != NAMES:
        raise ValueError('unexpected member list')
    entries = []
    for row in rows:
        start, n = row['offset'], row['size']
        crc = zlib.crc32(memoryview(blob)[start:start+n])
        entries.append('    {"%s",%du,0x%08xu},' % (row['name'], n, crc))
    result = 'static const struct { const char *name; UINT32 size,crc; } nx_members[] = {\n'
    result += '\n'.join(entries) + '\n};'
    if header is not None and result not in header:
        raise ValueError('member sizes or CRCs differ from the R328 binding')
    return result


STUB = r'''
#include "Nx769jXnup.h"
#include "Nx769jLoaderMemory.h"
#include "Nx769jBootLayout.h"
// Remap the ABL window into the QEMU virt machine's RAM.
#undef NX_BASE
#undef NX_LIMIT
#define NX_BASE 0x41000000u
#define NX_LIMIT 0x51000000u
#define INPUT ((uint8_t *)0x48000000u)
#define COPY ((uint8_t *)0x50000000u)
#define EfiLoaderData 2
#define EFI_SUCCESS 0
#define EFI_INVALID_PARAMETER (1ULL<<63 | 2)
#define EFI_BAD_BUFFER_SIZE (1ULL<<63 | 4)
#define EFI_DEVICE_ERROR (1ULL<<63 | 7)
#define EFI_NOT_FOUND (1ULL<<63 | 14)
#define EFI_CRC_ERROR (1ULL<<63 | 27)
#define EFI_COMPROMISED_DATA (1ULL<<63 | 33)
#define EFI_ERROR(s) (((s) >> 63) != 0)
typedef uint64_t UINT64, UINTN, EFI_STATUS;
typedef uint32_t UINT32;
typedef uint8_t UINT8;
typedef void VOID;
typedef void *EFI_HANDLE;
typedef struct {
    EFI_STATUS (*CalculateCrc32)(VOID *,UINTN,UINT32 *);
    EFI_STATUS (*AllocatePool)(unsigned,UINTN,VOID **);
} EFI_BOOT_SERVICES;
static struct { EFI_BOOT_SERVICES *BootServices; } system_table;
#define System (&system_table)
#include "Nx769jLoaderCrc.h"

static __attribute__((noreturn)) void finish(const char *msg, unsigned status) {
    while (*msg) *(volatile UINT32 *)0x09000000=(uint8_t)*msg++;
    const UINT64 args[2]={0x20026,status};
    register UINT64 op __asm__("x0")=0x20;
    register const UINT64 *arg __asm__("x1")=args;
    __asm__ volatile("hlt #0xf000" : "+r"(op) : "r"(arg) : "memory");
    for (;;) __asm__ volatile("wfe");
}
#define TEXT_(x) #x
#define TEXT(x) TEXT_(x)
#define CHECK(x) do { if (!(x)) finish("FAIL line " TEXT(__LINE__) " " #x "\n",1); } while (0)
static unsigned calls,allocations,stage,inject;
static UINT32 table[256];
static EFI_STATUS service(VOID *data,UINTN n,UINT32 *out) {
    ++calls;
    if (!data || !n || !out) return EFI_INVALID_PARAMETER;
    const UINT8 *p=data;
    UINT32 crc=~0u;
    while (n--) crc=(crc>>8)^table[(UINT8)crc ^ *p++];
    *out=~crc;
    // Even a matching result must be rejected if EFI reports failure.
    return inject ? EFI_DEVICE_ERROR : EFI_SUCCESS;
}
static EFI_STATUS allocate(unsigned type,UINTN n,VOID **dst) {
    CHECK(type==EfiLoaderData && n==PAYLOAD_BYTES && stage==4);
    ++allocations;
    *dst=COPY;
    return EFI_SUCCESS;
}
static void fv_step(const char *s) { stage=(s[0]-'0')*10u+(s[1]-'0'); }
'''


PROBE = r'''
static void vectors(EFI_BOOT_SERVICES *bs) {
    _Alignas(8) UINT8 bytes[4112];
    for (unsigned i=0;i<sizeof(bytes);++i) bytes[i]=(UINT8)(i*97+43);
    UINT32 crc=123;
    CHECK(nx_loader_crc32(bs,NULL,1,&crc)==EFI_INVALID_PARAMETER && crc==123);
    CHECK(nx_loader_crc32(bs,bytes,0,&crc)==EFI_INVALID_PARAMETER && crc==123);
    CHECK(nx_loader_crc32(bs,bytes,1,NULL)==EFI_INVALID_PARAMETER);
    CHECK(!nx_loader_crc32(bs,"123456789",9,&crc) && crc==0xcbf43926u);
    for (unsigned i=0;i<sizeof(cases)/sizeof(*cases);++i) {
        const UINT8 *p=bytes+cases[i].offset;
        CHECK(!nx_loader_crc32(bs,p,cases[i].size,&crc) && crc==cases[i].crc);
    }
}
void probe(void) {
    UINT64 el,isar0,sctlr;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
    CHECK(el==EXPECT_EL*4);
    // Turn on architectural alignment faults before testing every prefix.
    if (el==4) {
        __asm__ volatile("mrs %0, sctlr_el1" : "=r"(sctlr));
        __asm__ volatile("msr sctlr_el1, %0\nisb" :: "r"(sctlr|2) : "memory");
    } else {
        __asm__ volatile("mrs %0, sctlr_el2" : "=r"(sctlr));
        __asm__ volatile("msr sctlr_el2, %0\nisb" :: "r"(sctlr|2) : "memory");
    }
    __asm__ volatile("mrs %0, ID_AA64ISAR0_EL1" : "=r"(isar0));
    CHECK(((isar0>>16)&15)==1);
#ifdef NX_LOADER_FAST_RESIDENT
    for (UINT64 i=0;i<16;i++)
        CHECK(nx_loader_has_crc32((i<<16)|0xfffffffffff0ffffULL)==(i==1));
#endif
    for (unsigned i=0;i<256;i++) {
        UINT32 v=i;
        for (unsigned bit=0;bit<8;bit++) v=(v>>1)^((0u-(v&1u))&0xedb88320u);
        table[i]=v;
    }
    EFI_BOOT_SERVICES bs={service,allocate};
    System->BootServices=&bs;
    vectors(&bs);
    calls=0;
    *(UINT64 *)(NX_BASE+16)=NX_FAT+NX_FAT_LEGACY;
    struct nx_boot_info *info=(void *)(NX_BASE+NX_INFO);
    info->signature=NX_SIGNATURE; info->fdt=0x47e00000u; info->fdt_size=4096;
    info->xnup=(UINTN)INPUT; info->xnup_size=PAYLOAD_BYTES; info->xnup_crc=PAYLOAD_CRC;
    info->initrd=info->xnup+PAYLOAD_BYTES; info->initrd_size=4096;
    VOID *p=NULL;
    UINTN n=0;
    ++info->xnup;
    CHECK(read_payload(NULL,&p,&n)==EFI_COMPROMISED_DATA && stage==2 && !calls && !allocations);
    --info->xnup;
    // This byte is in the last member's alignment padding, outside its CRC.
    INPUT[PAYLOAD_BYTES-1]^=1;
    CHECK(read_payload(NULL,&p,&n)==EFI_CRC_ERROR && stage==3 && !allocations && !p && !n);
    INPUT[PAYLOAD_BYTES-1]^=1;
    if (!EXPECT_ARM) {
        inject=1;
        CHECK(read_payload(NULL,&p,&n)==EFI_CRC_ERROR && stage==3 && !allocations && !p && !n);
        inject=0;
    }
    calls=0;
    CHECK(read_payload(NULL,&p,&n)==EFI_SUCCESS && stage==4 && p==COPY && n==PAYLOAD_BYTES);
    CHECK(allocations==1 && calls==(EXPECT_ARM ? 0 : 1));
    struct nx_xnup_directory d;
    CHECK(nx_xnup_parse(p,n,95900000,&d) && d.count==8);
    INPUT[32]^=1;
    CHECK(resident_members(&d) && calls==(EXPECT_ARM ? 0 : 9));
    INPUT[32]^=1;
    if (!EXPECT_ARM) {
        inject=1;
        CHECK(!resident_members(&d) && calls==10);
        inject=0;
    }
    --d.count;
    CHECK(!resident_members(&d));
    ++d.count;
    for (unsigned i=0;i<d.count;i++) {
        struct nx_xnup_entry *e=&d.entries[i];
        --e->size;
        CHECK(!resident_members(&d));
        ++e->size;
        UINT8 *last=(UINT8 *)e->data+e->size-1;
        *last^=1;
        calls=0;
        CHECK(!resident_members(&d) && calls==(EXPECT_ARM ? 0 : i+1));
        *last^=1;
    }
    CHECK(resident_members(&d));
    finish(EXPECT_ARM ? "PASS ARM CRC32\n" : "PASS EFI fallback\n",0);
}
__asm__(".text\n.global _start\n_start:\nldr x0, =0x40f00000\nmov sp, x0\nbl probe\n");
'''


def fixture(blob, header=None):
    loader = (SRC / 'ResidentLoader.c').read_text()
    members = (SRC / 'Nx769jResidentService.h').read_text()
    read = loader[loader.index('static EFI_STATUS read_payload('):]
    verify = members[members.index('static int resident_members('):]
    data = bytes((i*97+43) & 255 for i in range(4112))
    lengths = (*range(1, 73), 127, 128, 129, 255, 256, 257, 4095, 4096, 4097)
    cases = 'static const struct { unsigned offset,size,crc; } cases[] = {\n'
    for off in range(8):
        for size in lengths:
            cases += f'{{{off},{size},{zlib.crc32(data[off:off+size])}u}},\n'
    return '\n'.join((f'#define PAYLOAD_BYTES {len(blob)}u',
                      f'#define PAYLOAD_CRC 0x{zlib.crc32(blob):08x}u', STUB,
                      binding(blob, header), cases + '};',
                      loader[loader.index('void *memcpy('):loader.index('void *memset(')],
                      read[:read.index('\n#else')], verify[:verify.index('\n#ifdef NX_LOADER_XNU_UFS')],
                      PROBE))


class LoaderCrc(unittest.TestCase):
    def test_scope(self):
        code = (SRC / 'ResidentLoader.c').read_text()
        self.assertIn('EFI_ERROR(nx_loader_crc32(bs,base,info->xnup_size,&crc))', code)
        self.assertIn('!resident_members(directory)', code)
        self.assertIn('bs->CalculateCrc32((VOID *)driver_view.payload', code)
        self.assertIn('Nx769jLoaderCrc.h', (ROOT / 'scripts/build-nx769j-resident-loader.py').read_text())

    @unittest.skipUnless(CLANG and Path(CLANG).is_file() and Path(QEMU).is_file(),
                         'AArch64 QEMU and Clang required')
    def test_qemu(self):
        synthetic = XNUP['pack']([(name, bytes([i+1])*(33+i*2)) for i, name in enumerate(NAMES)])
        self.exercise(synthetic)
        if source := os.getenv('NX769J_TEST_LOADER_XNUP'):
            path = Path(source)
            self.assertTrue(path.is_file() and not path.is_symlink())
            self.assertEqual(path.stat().st_size, 75034808)
            blob = path.read_bytes()
            header = (path.parent.parent / 'inputs/ResidentBinding.h').read_bytes()
            self.assertEqual(hashlib.sha256(blob).hexdigest(), R328)
            self.assertEqual(hashlib.sha256(header).hexdigest(), BINDING)
            self.exercise(blob, header.decode('ascii'))

    def exercise(self, blob, header=None):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            src, elf, payload = work/'probe.c', work/'probe.elf', work/'payload.bin'
            src.write_text(fixture(blob, header))
            payload.write_bytes(blob)
            for enabled, el in ((True, 1), (True, 2), (False, 1)):
                with self.subTest(size=len(blob), enabled=enabled, el=el):
                    arm = enabled and el == 1
                    flags = ['-DNX_LOADER_FAST_RESIDENT=1'] if enabled else []
                    subprocess.run([CLANG, '--target=aarch64-none-elf', '-O2', '-ffreestanding', '-fno-builtin',
                                    '-mgeneral-regs-only', '-mstrict-align', '-fno-stack-protector', '-nostdlib',
                                    '-Wall', '-Wextra', '-Werror', '-Wl,-Ttext,0x40400000', '-Wl,-e,_start',
                                    '-I', SRC, '-I', ROOT/'firmware/Platforms/ZTE/nx769jPkg/Include',
                                    *flags, f'-DEXPECT_ARM={int(arm)}', f'-DEXPECT_EL={el}', src, '-o', elf],
                                   check=True, timeout=30)
                    machine = 'virt,virtualization=on' if el == 2 else 'virt'
                    result = subprocess.run([QEMU, '-machine', machine, '-cpu', 'cortex-a72', '-m', '384M',
                                             '-display', 'none', '-monitor', 'none', '-nic', 'none', '-serial', 'stdio',
                                             '-semihosting-config', 'enable=on,target=native',
                                             '-device', f'loader,file={elf},cpu-num=0',
                                             '-device', f'loader,file={payload},addr=0x48000000,force-raw=on'],
                                            capture_output=True, timeout=120)
                    log = result.stdout + result.stderr
                    self.assertEqual(result.returncode, 0, log)
                    self.assertIn(b'PASS ARM CRC32' if arm else b'PASS EFI fallback', log)
                    print(f'EL{el} fast={int(enabled)} bytes={len(blob)} members=8 vectors=648',
                          result.stdout.decode().strip(), flush=True)


if __name__ == '__main__':
    unittest.main()
