"""Check the 24A446 resident mount patch without mounting a filesystem."""
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches/xnu-12377/nx769j-resident-hfs.patch'
SEED = runpy.run_path(str(ROOT / 'scripts/build-nx769j-hfs-seed.py'))
TEXT = PATCH.read_text(encoding='utf-8')
ADDED = '\n'.join(s[1:] for s in TEXT.splitlines() if s.startswith('+') and not s.startswith('+++'))
CC = shutil.which('cc') or shutil.which('clang')


class ResidentHfsMount(unittest.TestCase):
    def test_registration_and_selector(self):
        series = (PATCH.parent / 'series').read_text().splitlines()
        self.assertEqual(series.count(PATCH.name), 1)
        registration = TEXT.split('--- a/bsd/vfs/kpi_vfs.c')[0]
        self.assertIn('VFC_VFSLOCALARGS', registration)
        self.assertNotIn('VFC_VFSCANMOUNTROOT', registration)
        for suffix in ('vfsops', 'vnodeop_opv_desc', 'specop_opv_desc', 'fifoop_opv_desc'):
            self.assertEqual(registration.count('&hfs_' + suffix), 1)
        self.assertIn('PE_parse_boot_argn("nx-hfs"', ADDED)
        self.assertIn('hfs != 1 || !desktop || !nx769j_desktop_arg("nx-owner-disk", 1)', ADDED)
        self.assertIn('error = nx769j_hfs_request(&request, scratch);\n\t} else {\n\t\terror = copyout("ramfs"', ADDED)
        self.assertIn('if (!error && hfs) error = nx769j_hfs_validate(data_mount);', ADDED)
        self.assertIn('hfs ? "hfs" : "ramfs"', ADDED)

    def test_persistent_state(self):
        self.assertIn('create_only ? O_EXCL | O_NOFOLLOW_ANY : O_TRUNC | O_NOFOLLOW', ADDED)
        self.assertIn('if (hfs && disabled_error == EEXIST)', ADDED)
        self.assertIn('if (hfs && disabled_error) error = disabled_error;', ADDED)
        self.assertIn('if (!persistent) {\n\t\tnative_gestalt_cache_drop(p, scratch);', ADDED)
        self.assertIn('native_gpu_addon_prepare(p, scratch, hfs != 0);', ADDED)

    @unittest.skipUnless(CC, 'host C compiler required')
    def test_real_mount_helpers(self):
        start = ADDED.index('extern dev_t nx769j_resident_device')
        helpers = ADDED[start:ADDED.index('\n#endif', start)]
        code = (MOCK + helpers + CASES).replace('EXPECTED_STAMP', json.dumps(SEED['STAMP'].decode()))
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'mount-check'
            subprocess.run([CC, '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                            '-x', 'c', '-', '-o', exe], input=code, text=True, check=True)
            subprocess.run([exe], check=True, timeout=10)

    @unittest.skipUnless(os.getenv('NX769J_XNU_WORK'), 'set NX769J_XNU_WORK to the R255 XNU tree')
    def test_replay_and_reverse(self):
        base = Path(os.environ['NX769J_XNU_WORK'])
        files = ['bsd/kern/kern_exec.c', 'bsd/vfs/vfs_conf.c', 'bsd/vfs/kpi_vfs.c']
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name in files:
                (work / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(base / name, work / name)
            subprocess.run(['git', 'init', '-q'], cwd=work, check=True)
            cmd = ['git', '-c', 'core.autocrlf=false', 'apply', '--whitespace=error']
            subprocess.run([*cmd, PATCH], cwd=work, check=True)
            source = (work / files[0]).read_text()
            block = source[source.index('native_owner_data_prepare(proc_t'):]
            order = ['"nx769j-ufs-ro", 1', '"nx769j-root", 1', '"data-persist", 0',
                     '"sheng-data-persist", 0', 'nx769j_hfs_request(&request, scratch)',
                     'nx769j_apps_mount(p, scratch)', 'error = mount(p, &request, &result)',
                     'nx769j_hfs_validate(data_mount)', 'nx769j_wallpaper_mount(p, scratch)',
                     'native_gpu_addon_prepare(p, scratch, hfs != 0)',
                     'if (data_error) panic(']
            offset = 0
            for anchor in order:
                offset = block.index(anchor, offset) + len(anchor)
            subprocess.run([*cmd, '--reverse', PATCH], cwd=work, check=True)
            for name in files:
                self.assertEqual((base / name).read_bytes(), (work / name).read_bytes())


MOCK = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef int dev_t;
typedef uintptr_t user_addr_t, user64_addr_t;
typedef void *vfs_context_t;
typedef struct fs {const char *f_fstypename; int flags;} *mount_t;
typedef struct node {int device; mount_t fs; int type;} *vnode_t;
struct mount_args {user_addr_t type,path; int flags; user_addr_t data;};
enum {NODEV=-1,EAUTH=300,MNT_NOATIME=0x10000000,MNT_JOURNALED=0x800000,MNT_RDONLY=1,
      VNODE_LOOKUP_NOFOLLOW_ANY=8,UIO_READ,UIO_SYSSPACE,IO_NOAUTH};
static struct fs root={"apfs",MNT_RDONLY}, var={"hfs",MNT_NOATIME|MNT_JOURNALED};
static struct node system_device={1,&root,1},disk={2,&var,1},marker={0,&var,2};
static vnode_t rootvnode=&system_device;
static dev_t native_owner_data_device, expected=2;
static char native_owner_data_device_path[64], contents[]=EXPECTED_STAMP;
static int marker_len=sizeof(contents)-1,refs,lookup_error,copy_error,read_error;
static bool authorized=true;
#define vnode_mount(v) ((v)->fs)
#define vnode_specrdev(v) ((v)->device)
#define vfs_flags(m) ((m)->flags)
#define vfs_isrdonly(m) ((m)->flags & MNT_RDONLY)
#define vfs_statfs(m) (m)
#define vnode_isblk(v) ((v)->type==1)
#define vnode_isreg(v) ((v)->type==2)
#define vfs_context_current() NULL
#define vfs_context_ucred(ctx) NULL
#define vfs_context_proc(ctx) NULL
#define strlcpy(a,b,n) snprintf(a,n,"%s",b)
dev_t nx769j_resident_device(unsigned i) {assert(i==1 || i==2);return i==1?1:expected;}
static bool native_verified_block_root_authorized(dev_t id) {return id==1 && authorized;}
static vnode_t vfs_devvp(mount_t m) {refs++;return m==&root?&system_device:&disk;}
static void vnode_put(vnode_t v) {assert(v && refs>0);refs--;}
static int copyout(const void *p,user_addr_t dst,size_t n) {
    if (copy_error) return copy_error;
    memcpy((void *)dst,p,n);return 0;
}
static int vnode_lookup(const char *name,int flags,vnode_t *v,vfs_context_t ctx) {
    assert(flags==VNODE_LOOKUP_NOFOLLOW_ANY);
    if (lookup_error) return lookup_error;
    if (!strcmp(name,"/dev/nxvar")) *v=&disk;
    else {assert(!strcmp(name,"/private/var/.nx769j-hfs-seed"));*v=&marker;}
    refs++;return 0;
}
static int vn_rdwr(int op,vnode_t v,char *dst,int n,int at,int seg,int flags,
                   void *cred,int *resid,void *p) {
    assert(v==&marker && op==UIO_READ && !at && n==(int)sizeof(contents));
    memcpy(dst,contents,marker_len);*resid=n-marker_len;return read_error;
}
"""

CASES = r"""
int main(void) {
    uint64_t page[512]={0};
    uintptr_t scratch=(uintptr_t)page;
    struct mount_args req={.type=scratch+0x100};
    assert(!nx769j_hfs_request(&req,scratch) && !refs);
    assert(req.flags==MNT_NOATIME && !strcmp((char *)req.type,"hfs"));
    struct nx769j_hfs_args args;
    memcpy(&args,(void *)req.data,sizeof(args));
    assert(!strcmp((char *)args.fspec,"/dev/nxvar") && args.mask==0755 && !args.journal_disable);
    root.flags=0;assert(nx769j_hfs_request(&req,scratch)==EAUTH);root.flags=MNT_RDONLY;
    authorized=false;assert(nx769j_hfs_request(&req,scratch)==EAUTH);authorized=true;
    expected=NODEV;assert(nx769j_hfs_request(&req,scratch)==ENXIO);expected=2;
    disk.type=2;assert(nx769j_hfs_request(&req,scratch)==ENXIO);disk.type=1;
    copy_error=EFAULT;assert(nx769j_hfs_request(&req,scratch)==EFAULT);copy_error=0;
    assert(!nx769j_hfs_validate(&var) && native_owner_data_device==2 && !refs);
    disk.device=1;assert(nx769j_hfs_validate(&var)==EINVAL);disk.device=2;
    var.flags=MNT_NOATIME;assert(nx769j_hfs_validate(&var)==EINVAL);
    var.flags=MNT_JOURNALED|MNT_NOATIME|MNT_RDONLY;assert(nx769j_hfs_validate(&var)==EINVAL);
    var.flags&=~MNT_RDONLY;
    marker.fs=&root;assert(nx769j_hfs_validate(&var)==EAUTH);marker.fs=&var;
    marker.type=1;assert(nx769j_hfs_validate(&var)==EAUTH);marker.type=2;
    lookup_error=ENOENT;assert(nx769j_hfs_validate(&var)==ENOENT);lookup_error=0;
    read_error=EIO;assert(nx769j_hfs_validate(&var)==EIO);read_error=0;
    marker_len--;assert(nx769j_hfs_validate(&var)==EAUTH);
    marker_len+=2;assert(nx769j_hfs_validate(&var)==EAUTH);
    marker_len--;contents[0]^=1;assert(nx769j_hfs_validate(&var)==EAUTH);
    assert(!refs);
}
"""


if __name__ == '__main__':
    unittest.main()
