"""Exercise the native grow call site with an isolated VFS and no block device."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CC = os.environ.get('CC') or shutil.which('cc')

SHIM = r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
enum { VFS_KERNEL_EVENT=1, MNT_RDONLY=1, MNT_JOURNALED=2 };
struct vfsstatfs {
    const char *f_fstypename;
    uint32_t f_bsize;
    uint64_t f_blocks,f_bfree,f_bavail;
};
struct hfsmount { int id; };
typedef struct hfsmount *mount_t;
typedef void *vfs_context_t;
static struct hfsmount vol;
static struct vfsstatfs stats;
static unsigned mode, calls, refreshed;
static void *vfs_fsprivate(mount_t mp) { return mode==1 ? NULL : mp; }
static vfs_context_t vfs_context_current(void) { return mode==2 ? NULL : &vol; }
static struct vfsstatfs *vfs_statfs(mount_t mp) {
    assert(mp==&vol);
    return (mode==3 || (mode==13 && refreshed)) ? NULL : &stats;
}
static int nx769j_desktop_arg(const char *key,int value) {
    assert(!strcmp(key,"nx-hfs-grow") && value==1);
    return mode!=5;
}
static int vfs_flags(mount_t mp) {
    return mode==6 ? MNT_JOURNALED|MNT_RDONLY : mode==7 ? 0 : MNT_JOURNALED;
}
int nx769j_hfs_shadow_grow_ready(void) { return mode!=9 && !(mode==15 && refreshed); }
int32_t nx769j_hfs_shadow_budget(void) { return 240000; }
uint64_t nx769j_owner_hfs_blocks(void) { return mode==10 ? 786432 : 4194304; }
int hfs_extendfs(struct hfsmount *hfsmp,uint64_t bytes,vfs_context_t ctx) {
    assert(hfsmp==&vol && ctx==&vol && bytes==(16ULL<<30) && !calls++);
    return mode==11 ? ENOSPC : 0;
}
static int vfs_update_vfsstat(mount_t mp,vfs_context_t ctx,int event) {
    assert(calls==1 && mp==&vol && ctx==&vol && event==VFS_KERNEL_EVENT && !refreshed++);
    if (mode==12) return ENXIO;
    if (mode!=14) stats.f_blocks=4194304;
    if (mode==16) stats.f_bavail=240001;
    if (mode==17) stats.f_bfree=4194305;
    if (mode==18) stats.f_bavail=0;
    return 0;
}
#include "Nx769jHfsShadowGrow.inc"
int main(void) {
    for (mode=0;mode<=19;mode++) {
        calls=refreshed=0;
        stats=(struct vfsstatfs){"hfs",4096,786432,390000,240000};
        if (mode==4) stats.f_fstypename="apfs";
        if (mode==8) stats.f_blocks=4194304;
        if (mode==19) stats.f_bsize=512;
        int err=nx769j_hfs_grow_shadow(&vol);
        if (!mode) {
            assert(!err && calls==1 && refreshed==1);
            assert(nx769j_hfs_grow_shadow(&vol)==EINVAL && calls==1);
        } else if (mode<=10 || mode==19) assert(err==EINVAL && !calls && !refreshed);
        else if (mode==11) assert(err==ENOSPC && calls==1 && !refreshed);
        else assert(err==(mode==12?ENXIO:EIO) && calls==1 && refreshed==1);
    }
}
'''


class ShadowGrowth(unittest.TestCase):
    @unittest.skipUnless(CC, 'C11 compiler required')
    def test_native_mount_and_profile_exclusions(self):
        flags = ['-std=c11', '-Wall', '-Werror', '-DNX769J_HFS_SHADOW_GROW=1',
                 '-DNX769J_HFS_BV4=1', '-I', str(ROOT / 'package/storage'), '-x', 'c', '-']
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'grow'
            for flag in ('', 'NX769J_HFS_16G', 'NX769J_HFS_LS_ARCHIVE', 'NX769J_HFS_EXPLICIT_D',
                         'NX769J_CALENDAR_CACHE', 'NX769J_HFS_SESSION_TRIAL', 'NX769J_HFS_BV4_PROBE'):
                extra = ['-DNX769J_HFS_SHADOW=1', f'-D{flag}=1'] if flag else []
                error = subprocess.run([CC, *extra, *flags, '-fsyntax-only'], input=SHIM,
                                       capture_output=True, text=True)
                self.assertNotEqual(error.returncode, 0)
                self.assertIn('Shadow growth requires',error.stderr)
            subprocess.run([CC, '-DNX769J_HFS_SHADOW=1', *flags, '-o', exe], input=SHIM,
                           text=True, check=True)
            subprocess.run([exe],check=True,timeout=10)


if __name__ == '__main__':
    unittest.main()
