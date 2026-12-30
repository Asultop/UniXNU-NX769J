"""Check resident-only DRAM transfers, identical GOP frames and observer timing."""
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = runpy.run_path(str(ROOT/'scripts/test_nx769j_native_loader.py'))
CC = os.getenv('CC') or shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')


MEMORY = r'''
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "Nx769jMachO.h"

static void check_kernel(const char *name) {
    FILE *file = fopen(name,"rb");
    assert(file && !fseek(file,0,SEEK_END));
    long size = ftell(file);
    assert(size > 0 && size <= (128 << 20));
    rewind(file);
    uint8_t *raw = malloc(size);
    assert(raw && fread(raw,1,size,file)==(size_t)size && !fclose(file));
    struct nx_macho_image m;
    assert(nx_macho_inspect(raw,size,&m)==NX_MACHO_OK);
    size_t span = m.high-m.low;
    assert(span && span <= (128u << 20));
    uint8_t *actual = malloc(span+64), *ref = malloc(span+64);
    assert(actual && ref);
    memset(actual,0xd1,span+64);
    memset(ref,0xd1,span+64);
    for (uint32_t i=0;i<m.count;++i) {
        const struct nx_macho_segment *s = &m.segments[i];
        uint8_t *p = ref+32+(s->address-m.low);
        memcpy(p,raw+s->fileoff,s->filebytes);
        memset(p+s->filebytes,0,s->size-s->filebytes);
    }
    assert(nx_macho_stage(raw,size,actual+32,span-1,&m)==NX_MACHO_CAPACITY);
    for (size_t i=0;i<span+64;++i) assert(actual[i]==0xd1);
    assert(nx_macho_stage(raw,size,actual+32,span,&m)==NX_MACHO_OK);
    assert(!memcmp(actual,ref,span+64));
    printf("PASS staged %u segments, %zu-byte span, gaps and guards unchanged\n",m.count,span);
    free(raw); free(actual); free(ref);
}

int main(int argc, char **argv) {
    _Alignas(16) uint8_t src[528], actual[528], ref[528];
    for (unsigned i=0;i<sizeof(src);++i) src[i]=(uint8_t)(131*i+73);
    for (unsigned a=0;a<16;++a) for (unsigned b=0;b<16;++b) {
        for (unsigned n=0;n<=512;++n) {
            memset(actual,0x6c,sizeof(actual));
            memset(ref,0x6c,sizeof(ref));
            nx_loader_copy(actual+a,src+b,n);
            memcpy(ref+a,src+b,n);
            assert(!memcmp(actual,ref,sizeof(ref)));
            int value=(int)b*93-255;
            nx_loader_fill(actual+a,value,n);
            memset(ref+a,value,n);
            assert(!memcmp(actual,ref,sizeof(ref)));
        }
    }
    for (unsigned i=1;i<=256;++i) {
        uint8_t *from=malloc(i), *to=malloc(i);
        assert(from && to);
        memcpy(from,src,i);
        nx_loader_copy(to,from,i);
        assert(!memcmp(to,src,i));
        nx_loader_fill(to,0,i);
        for (unsigned j=0;j<i;++j) assert(!to[j]);
        free(from); free(to);
    }
    for (int i=1;i<argc;++i) check_kernel(argv[i]);
    return 0;
}
'''

PROGRESS = r'''
#include <assert.h>
#include <stdio.h>
#include <string.h>
#define NX_RESIDENT_FULLSCREEN 1
#include "Nx769jBootLog.h"
#include "Nx769jLoaderProgress.h"

static unsigned char font[256*16];
static uint32_t frame[NX_BOOT_HEIGHT][NX_BOOT_WIDTH], reference[NX_BOOT_WIDTH];
static struct nx_boot_log logbook;

static unsigned paint(unsigned *drawn, unsigned stage, unsigned fault, const char *title) {
    if (*drawn==logbook.serial || fault) nx_boot_line(&logbook,title);
    unsigned rows=0;
    for (unsigned y=0;y<NX_BOOT_HEIGHT;++y) {
        if (nx_loader_dirty_row(y,*drawn,logbook.serial,stage,fault)) {
            nx_boot_row(frame[y],font,&logbook,y,title,stage,fault);
            ++rows;
        }
        nx_boot_row(reference,font,&logbook,y,title,stage,fault);
        assert(!memcmp(frame[y],reference,sizeof(reference)));
    }
    *drawn=logbook.serial;
    return rows;
}

int main(void) {
    for (unsigned i=0;i<sizeof(font);++i) font[i]=(unsigned char)(17*i+9);
    memset(frame,0x6d,sizeof(frame));
    unsigned drawn=0, total=0;
    for (unsigned stage=1;stage<=16;++stage) {
        char title[32];
        snprintf(title,sizeof(title),"firmware stage %u",stage);
        unsigned n=paint(&drawn,stage,0,title);
        assert(n==(stage==1 || stage==16 ? NX_BOOT_HEIGHT : 140));
        total+=n;
    }
    printf("PASS 16 equal frames, %u of %u rows written\n",total,16*NX_BOOT_HEIGHT);
    assert(paint(&drawn,15,0,"firmware stage 16")==76);
    nx_boot_line(&logbook,"one");
    nx_boot_line(&logbook,"two");
    assert(paint(&drawn,15,0,"new title")==172);
    assert(paint(&drawn,15,1,"fatal error")==NX_BOOT_HEIGHT);
    for (unsigned i=0;i<70;++i) {
        nx_boot_line(&logbook,i%2?"odd":"even");
        unsigned rows=paint(&drawn,10,0,"rolling");
        if (drawn>NX_LOG_ROWS) assert(rows==NX_BOOT_HEIGHT);
    }
    logbook=(struct nx_boot_log){0};
    assert(paint(&drawn,1,0,"restarted")==NX_BOOT_HEIGHT);

    struct nx_loader_progress p={.first=19200000,.paint_ticks=19200,.draws=20,.rows=5000};
    for (unsigned i=1;i<16;++i) p.work[i]=i*19200;
    char log[3072]="NX769J resident loader 24A446\r\n";
    char original[3072];
    memcpy(original,log,sizeof(log));
    nx_loader_report(log,32,&p,19584000,19200000);
    nx_loader_report(log,sizeof(log),&p,19584000,0);
    nx_loader_report(log,sizeof(log),&p,19200001,19200000);
    nx_loader_report(log,sizeof(log),&p,19199999,19200000);
    assert(!memcmp(log,original,sizeof(log)));
    nx_loader_report(log,sizeof(log),&p,19584000,19200000);
    assert(strstr(log,"NX769J resident loader 24A446\r\nNX769J EFI PERF start_us=1000000 pre_cpu1_us=1020000"));
    assert(strstr(log,"total_us=20000 gop_us=1000 draws=20 rows=5000"));
    assert(strstr(log,"NX769J EFI WORK crc_us=1000 snapshot_us=1000"));
    assert(strstr(log,"map_us=1000 service_us=4000\r\n"));
    return 0;
}
'''


class LoaderProgress(unittest.TestCase):
    @unittest.skipUnless(CC, 'a host C compiler is required')
    def test_transfers_and_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kernel = root/'synthetic.macho'
            kernel.write_bytes(TOOLS['kernel_fixture']())
            inputs = [kernel]
            if os.getenv('NX769J_TEST_LOADER_KERNEL'):
                inputs.append(Path(os.environ['NX769J_TEST_LOADER_KERNEL']))
            for name, code, args in [('memory',MEMORY,inputs),('progress',PROGRESS,[])]:
                with self.subTest(name=name):
                    source = root/(name+'.c')
                    source.write_text(code)
                    exe = root/(name+'.exe')
                    subprocess.run([CC,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                                    '-DNX_LOADER_FAST_RESIDENT=1','-I',str(ROOT/'firmware/xnup'),
                                    '-I',str(ROOT/'package/usb'),str(source),'-o',str(exe)],check=True)
                    subprocess.run([str(exe),*args],check=True,timeout=45)

    @unittest.skipUnless(TOOLS['QEMU'].is_file() and (TOOLS['LLVM']/'clang.exe').is_file(),
                         'ARM64 QEMU and Windows NDK required')
    def test_fast_staging_in_qemu(self):
        kernel = TOOLS['kernel_fixture']()
        bad = bytearray(kernel)
        struct.pack_into('<Q',bad,104+24,0xfffffff007004800)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            elf = root/'probe.elf'
            payload = root/'payload.bin'
            size = len(TOOLS['PACK']([('kernel',bytes(kernel))]))
            subprocess.run([str(TOOLS['LLVM']/'clang.exe'),'--target=aarch64-none-elf','-O2',
                            '-ffreestanding','-mgeneral-regs-only','-mstrict-align','-fno-stack-protector',
                            '-nostdlib','-Wall','-Wextra','-Werror','-Wl,-Ttext,0x40400000','-Wl,-e,_start',
                            '-DNX_LOADER_FAST_RESIDENT=1',f'-DNX_TEST_PAYLOAD_BYTES={size}',
                            str(ROOT/'firmware/xnup/MachOProbe.c'),'-o',str(elf)],check=True)
            for raw, expected in [(kernel,b'STAGED_ENTRY_RETURNED'),(bad,b'REJECT_UNCHANGED'),
                                  (TOOLS['threaded_fixture'](),b'SELF_RELOCATION_PENDING')]:
                payload.write_bytes(TOOLS['PACK']([('kernel',bytes(raw))]))
                result = subprocess.run([str(TOOLS['QEMU']),'-machine','virt','-cpu','cortex-a72',
                    '-m','256M','-display','none','-monitor','none','-nic','none','-serial','stdio',
                    '-semihosting-config','enable=on,target=native',
                    '-device',f'loader,file={elf},cpu-num=0',
                    '-device',f'loader,file={payload},addr=0x48000000,force-raw=on'],
                    capture_output=True,check=True,timeout=15)
                self.assertIn(b'NX769J MachO probe '+expected,result.stdout+result.stderr)


if __name__ == '__main__':
    unittest.main()
