"""Run the Resident RAMFS page path against instrumented XNU calls."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PRE = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdatomic.h>
#include <string.h>
typedef uintptr_t vm_offset_t, mach_vm_offset_t;
typedef int vm_map_t, kern_return_t, kma_flags_t;
typedef struct { int kmr_return, kmr_submap; } kmem_return_t;
typedef const char *vnode_t;
struct mach_vm_range {uintptr_t min_address, max_address;};
#define SECURITY_READ_ONLY_LATE(t) t
#define STARTUP(...)
#define KMEM_RANGE_REGISTER_DYNAMIC(...)
#define os_atomic_inc(p, o) (atomic_fetch_add(p,1)+1)
#define os_atomic_load(p, o) atomic_load(p)
enum {kernel_map=1, KERN_SUCCESS=0, KERN_NO_SPACE=3, KMA_NONE=0, KMA_ZERO=1,
      KMA_DATA=2, KMA_KOBJECT=4, KMA_NOPAGEWAIT=8, KMS_NONE=0, PAGE_SIZE=4096,
      VM_KERN_MEMORY_FILE=8, VM_MAP_CREATE_NEVER_FAULTS=2, VM_FLAGS_FIXED=0,
      VM_FLAGS_OVERWRITE=4};
static _Atomic uint64_t ramfs_pages_in_use;
static int status[3], calls[3], freed[3], name_refs, no_wait;
static kmem_return_t kmem_suballoc(int parent, uintptr_t *a, size_t size, int opt,
                                   int flags, int mode, int tag) {
    assert(parent==1 && *a==0x100000 && size==(320ull<<20) && opt==2);
    assert(flags==4 && !mode && tag==8);
    return (kmem_return_t){status[2],2};
}
static int kmem_alloc(int map, uintptr_t *addr, size_t bytes, int flags, int tag) {
    assert(bytes==PAGE_SIZE && flags==(7|(no_wait ? 8 : 0)) && tag==8);
    calls[map]++;
    *addr = map==2 ? 0x100000 : 0x80000;
    return status[map];
}
static void kmem_free(int m, uintptr_t a, size_t n) {
    assert(a && n==PAGE_SIZE);freed[m]++;
}
static int proc_selfpid(void){return 30;}
static const char *vnode_getname(vnode_t v){if(v) name_refs++; return v;}
static void vnode_putname(const char *s){assert(s && name_refs==1);name_refs--;}
"""
POST = r"""
int main(void) {
    nx_ramfs_map_init();
    assert(!nx_ramfs_map);
    ramfs_page_free(ramfs_page_alloc(true));
    assert(calls[1]==1 && freed[1]==1);
    nx_ramfs_range.min_address=0x100000;
    nx_ramfs_range.max_address=0x100000+NX_RAMFS_BYTES;
    status[2]=5;
    nx_ramfs_map_init();
    assert(!nx_ramfs_map);
    status[2]=0;
    nx_ramfs_map_init();
    assert(nx_ramfs_map==2);
    ramfs_page_free(ramfs_page_alloc(true));
    ramfs_page_free((void *)(nx_ramfs_range.max_address-PAGE_SIZE));
    ramfs_page_free((void *)nx_ramfs_range.max_address);
    assert(freed[2]==2 && freed[1]==2);
    no_wait=1;
    status[2]=6;
    assert(!ramfs_page_alloc(false) && calls[1]==1);
    status[2]=KERN_NO_SPACE;
    ramfs_page_free(ramfs_page_alloc(false));
    assert(calls[1]==2 && freed[1]==3);
    status[1]=KERN_NO_SPACE;
    assert(!ramfs_page_alloc(false));
    const char *files[] = {"_ATXInfoSuggestionStore.db","_ATXInfoSuggestionStore.db-wal",
        "_ATXInfoSuggestionStore.db-shm","_ATXInfoSuggestionStore.db-journal",
        "_ATXInfoSuggestionStore.db-extra",NULL};
    for (unsigned i=0;i<6;i++) nx_ramfs_write_event(files[i],0,32,9,10,0,0);
    for (unsigned i=0;i<50;i++) nx_ramfs_write_event(files[1],4096,32,9,10,3,28);
    assert(!name_refs);
}
"""


class FilePages(unittest.TestCase):
    def test_pinned_integration(self):
        tool = runpy.run_path(str(ROOT/'scripts/build-nx769j-resident-apfs.py'))
        repo = Path(os.getenv('NX769J_REFERENCE', ROOT/'3rds/nx789j-hakios-ios26'))
        src = subprocess.check_output(['git', '-C', repo, 'show',
                                       tool['REV']+':'+tool['RAMFS']]).decode()
        out = tool['ramfs_data_pages'](src)
        self.assertEqual(out.count('#include "Nx769jRamfsPages.inc"'), 1)
        self.assertIn('sp->f_bused = rm->rm_pages;', out)
        self.assertIn('ramfs_page_alloc(false)', out)
        self.assertIn('lck_mtx_unlock(&rm->rm_lock);\n\t\tnx_ramfs_write_event', out)
        with self.assertRaises(ValueError):
            tool['ramfs_data_pages'](src.replace('sp->f_bused = 0;', ''))

    def test_fallback_and_ownership(self):
        body = (ROOT/'package/storage/Nx769jRamfsPages.inc').read_text()
        body = body[body.index('#define NX_RAMFS_BYTES'):]
        with tempfile.TemporaryDirectory() as td:
            src = Path(td)/'pages.c'
            exe = Path(td)/'pages.exe'
            src.write_text(PRE + body + POST)
            subprocess.run([os.getenv('CC') or shutil.which('gcc') or 'clang',
                            '-std=c11', '-Wall', '-Wextra', '-Werror',
                            str(src), '-o', str(exe)], check=True)
            text = subprocess.check_output([exe], text=True)
            self.assertEqual(text.count('RAMFS submap full'), 1)
            self.assertEqual(text.count('cause=3 error=28'), 24)
            for i in range(1, 5):
                self.assertIn(f'db={i} off=0', text)
            self.assertNotIn('db=0', text)


if __name__ == '__main__':
    unittest.main()
