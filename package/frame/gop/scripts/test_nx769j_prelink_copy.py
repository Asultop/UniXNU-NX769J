#!/usr/bin/env python3
"""Replay prelink zero-fill changes with the pinned DBRDISK1 reader and a real fileset."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import struct
import subprocess
import tempfile

BOARD = Path(__file__).resolve().parents[1]
CASE = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define STATIC static
#define CONST const
#define SIZE_256MB (256u << 20)
#define KERNEL_LIMIT SIZE_256MB
#define EFI_PAGE_SIZE 4096u
#define EFI_PAGE_MASK 4095u
#define MAX_SEGMENTS 64
#define TRUE 1
#define FALSE 0
typedef unsigned char UINT8;
typedef uint32_t UINT32;
typedef uint64_t UINT64;
typedef size_t UINTN;
typedef char CHAR8;
typedef int BOOLEAN;
typedef void VOID;
typedef struct { UINT64 Address, Size, FileOffset, FileSize; UINT32 Protection; } SEGMENT;
typedef struct { SEGMENT Segments[64]; UINTN Count; UINT64 Base, End, Entry; } KERNEL;
#define ZeroMem(p,n) memset(p,0,n)
#define CopyMem memcpy
#define CompareMem memcmp
static UINT32 ReadUnaligned32(const UINT32 *p) { UINT32 w; memcpy(&w,p,4);return w; }
static UINT64 ReadUnaligned64(const UINT64 *p) { UINT64 w; memcpy(&w,p,8);return w; }
static UINT64 tick;
#define READ_SYSREG(x) (++tick)
#include "PackedRamdisk.h"
#include "Nx769jPrelinkCopy.h"
#include "Nx769jPrelinkTiming.h"
#include "image.h"

static void replay(const char *file, const char *packed) {
    UINT8 *kernel=malloc(length), *disk=malloc(bytes), *raw=malloc(length), *dst=malloc(length+4097);
    assert(kernel && disk && raw && dst);
    FILE *f=fopen(file,"rb");
    assert(f && fread(kernel,1,length,f)==length && !fclose(f));
    f=fopen(packed,"rb");
    assert(f && fread(disk,1,bytes,f)==bytes && !fclose(f));
    UINTN expanded; BOOLEAN sparse;
    assert(RamdiskLayout(disk,bytes,&expanded,&sparse) && sparse && expanded==length);
    memset(raw,0xa5,length);
    mNxSparseSaved=NxSparseClear(raw,expanded,disk,bytes);
    CopyRamdisk(raw,disk,bytes,TRUE);
    assert(!memcmp(kernel,raw,length));
    memset(dst,0x5a,length+4097);
    mNxFilesetSaved=NxFilesetClear(dst,length+4096,&image,length);
    for (UINTN i=0;i<image.Count;++i) {
        const SEGMENT *s=&image.Segments[i];
        assert(s->Address>=image.Base && s->Address-image.Base+s->FileSize<=length);
        memcpy(dst+(s->Address-image.Base),raw+s->FileOffset,s->FileSize);
    }
    assert(!memcmp(dst,kernel,length));
    for (UINTN i=length;i<length+4096;++i) assert(!dst[i]);
    assert(dst[length+4096]==0x5a && mNxFilesetSaved==length);
    assert(mNxSparseSaved==bytes-32-16*ReadUnaligned64((const UINT64 *)(disk+24)));
    printf("PASS fileset %zu segments, sparse %zu, fileset %zu redundant zero bytes omitted\n",
           image.Count,mNxSparseSaved,mNxFilesetSaved);
    free(kernel);free(disk);free(raw);free(dst);
}
static void boundaries(void) {
    unsigned char dst[8200], table[80]={0};
    for (int i=0;i<9;++i) {
        KERNEL k={.Segments={{4096,4096,0,4096,3},{8192,4096,4096,4096,3}},.Base=4096,.End=12288,.Count=2};
        switch(i) {
        case 0:k.Segments[0].FileSize--;break;
        case 1:k.Segments[0].Address--;break;
        case 2:k.Segments[1].FileOffset=0;break;
        case 3:k.Segments[1].Address--;break;
        case 4:k.Segments[1].Size=k.Segments[1].FileSize=UINT64_MAX;break;
        case 5:k.End=0;break;
        case 6:k.Count=0;break;
        case 7:k.Count=65;break;
        case 8:k.Segments[1].FileSize=0;break;
        }
        memset(dst,0xa5,sizeof(dst));
        assert(NxFilesetClear(dst,8193,&k,8192)==0);
        for (UINTN j=0;j<8193;++j)assert(!dst[j]);
        assert(dst[8193]==0xa5);
    }
    for (UINTN n=0;n<=sizeof(table);++n) {
        memset(dst,0x5a,sizeof(dst));
        table[24]=1;table[41]=16;
        assert(!NxSparseClear(dst,8192,table,n));
        for(UINTN j=0;j<8192;++j)assert(!dst[j]);
        assert(dst[8192]==0x5a);
    }
    char log[514];
    memset(log,'a',sizeof(log));log[2]=0;
    NxRecordTiming(log,513);assert(!log[2]);
    for (UINTN i=0;i<=18;++i) NxRecordStep(i);
    NxRecordStep(16);assert(mNxBeginTicks[15]==16 && mNxBeginTicks[16]==17);
    for (UINTN i=0;i<17;++i)mNxBeginTicks[i]=UINT64_MAX;
    mNxPaintTicks=mNxSparseSaved=mNxFilesetSaved=UINT64_MAX;
    NxRecordTiming(log,513);assert(!log[2]);
    NxRecordTiming(log,514);
    assert(!strncmp(log,"aaNX769J EFI PRELINK ",21) && strlen(log)<513 && log[513]=='a');
    puts("PASS 9 non-linear layouts, 81 sparse boundaries and bounded timing append");
}
int main(int argc,char **argv) {
    assert(argc==3);replay(argv[1],argv[2]);boundaries();
}
'''


def test(core, kernel, uefi=None):
    driver = core / 'drivers/DarwinBoot/DarwinBootPkg/Driver'
    assert sha256((driver / 'PackedRamdisk.h').read_bytes()).hexdigest() == \
        '8b3a326062baee88a179274e92df05a3a07792d25ef84daa23b71aa47b4a2326'
    data = kernel.read_bytes()
    assert struct.unpack_from('<I', data, 12)[0] == 12
    segment, offset = [], 32
    for _ in range(struct.unpack_from('<I', data, 16)[0]):
        kind, size = struct.unpack_from('<II', data, offset)
        if kind == 25:
            entry = struct.unpack_from('<QQQQ', data, offset+24)
            if entry[1]:
                segment.append(entry)
        offset += size
    assert 0 < len(segment) <= 64
    sparse = runpy.run_path(str(BOARD / 'scripts/nx769j_wifi_payload.py'))['pack'](data)
    if uefi:
        receipt = json.loads((uefi / 'uefi.json').read_bytes())
        assert receipt['kernel_sha256'] == sha256(data).hexdigest()
        assert receipt['single_fv_menu']['menu_seconds'] == 8
        loader = (uefi / 'DarwinBoot.efi').read_bytes()
        assert sha256(loader).hexdigest() == receipt['loader_sha256']
        assert b'NX769J EFI PRELINK hz=' in loader and b'18 DARWINENTER' in loader
        assert loader.count(sha256(data).digest()) == 1
        for name in ('Nx769jPrelinkCopy.h','Nx769jPrelinkTiming.h','Nx769jPrelinkProgress.h'):
            assert receipt['sources'][name] == sha256((BOARD/'firmware/charger'/name).read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        (work / 'test.c').write_text(CASE)
        (work / 'packed').write_bytes(sparse)
        entries = ','.join('{'+','.join(str(i)+'ULL' for i in row)+',0}' for row in segment)
        (work / 'image.h').write_text(
            'static const KERNEL image={{'+entries+'},'+str(len(segment))+','+
            str(min(x[0] for x in segment))+'ULL,'+str(max(x[0]+x[1] for x in segment))+'ULL,0};\n'
            f'static const UINTN length={len(data)}, bytes={len(sparse)};\n')
        for extra in ([], ['-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie']):
            subprocess.run(['gcc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', *extra,
                            '-I', driver, '-I', BOARD/'firmware/charger', work/'test.c', '-o', work/'run'],
                           check=True)
            subprocess.run([work/'run', kernel, work/'packed'], check=True, timeout=30)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('core', 'kernel'):
        parser.add_argument('--'+key, type=Path, required=True)
    parser.add_argument('--uefi', type=Path)
    test(**vars(parser.parse_args()))
