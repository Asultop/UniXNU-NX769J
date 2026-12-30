"""Exercise the staged application union with cold and warm lower vnodes."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCHES = ROOT / 'patches/xnu-12377'
CC = os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')

FIXTURE = r"""
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <stdbool.h>
#define MAXPATHLEN 256
#define NULLVP NULL
#define BIND_ROOT_INO 2
#define MNTK_PATH_FROM_ID 1
#define BINDM_FORCE_ROOT 2
#define VNODE_LOOKUP_NOFOLLOW_ANY 4
#define VNODE_LOOKUP_NOCROSSMOUNT 8
#define kalloc_data(n,f) malloc(n)
#define kfree_data(x,n) free(x)
typedef int vfs_context_t;
#define ino64_t uint64_t
typedef struct mount { int mnt_kern_flag, ro; const char *f_fstypename; } *mount_t;
typedef struct vnode {
    mount_t mp;
    int type, vid, refs, err;
    const char *path;
} *vnode_t;
struct bind_mount { int bindm_flags; vnode_t bindm_rootvp, bindm_lowerrootvp; int bindm_lowerrootvid; };
static struct mount volume={1,1,"apfs"}, overlay={1,1,"bindfs"};
static struct vnode root_node={&volume,1,11,0,0,"/sealed/staged"};
static struct vnode file={&volume,2,12,0,0,"/sealed/staged/A.app/Info.plist"};
static struct vnode top={&overlay,1,13,0,0,"/Applications"};
static struct vnode upper_node={&overlay,2,14,0,0,"/Applications/A.app/Info.plist"};
static struct bind_mount binding={2,&top,&root_node,11};
static vnode_t lower_node=&file;
static int matches_id=12, enters, lookups, fs_error, lookup_error;
#define MOUNTTOBINDMOUNT(mp) (&binding)
#define vnode_mount(v) ((v)->mp)
#define vfs_statfs(mp) (mp)
#define vfs_isrdonly(mp) ((mp)->ro)
#define vnode_vid(v) ((v)->vid)
#define vnode_isreg(v) ((v)->type==2)
#define vnode_isdir(v) ((v)->type==1)
#define VTOBIND(v) (v)
#define BINDVPTOLOWERVP(v) (lower_node)
#define BINDVPTOLOWERVID(v) (matches_id)
static void vnode_put(vnode_t v) { assert(v && v->refs>0); --v->refs; }
static int vnode_getwithvid(vnode_t v,int vid) {
    if (v->vid!=vid) return ENOENT;
    ++v->refs;
    return 0;
}
static int bindfs_root(mount_t mp,vnode_t *vp,int ctx) {
    assert(mp==&overlay && ctx==7);
    *vp=&top;
    ++top.refs;
    return 0;
}
static int VFS_VGET(mount_t mp,ino64_t ino,vnode_t *vp,int ctx) {
    assert(mp==&volume && ino==123 && ctx==7);
    *vp=&file;
    ++file.refs;
    return 0;
}
static int vn_getpath(vnode_t v,char *out,int *len) {
    assert(*len==MAXPATHLEN);
    *len=1;
    if (v->err) return v->err;
    strcpy(out,v->path);
    return 0;
}
int vn_getpath_fsenter(vnode_t v,char *out,int *len) {
    assert(*len==MAXPATHLEN && v->refs && v->err==ENOENT);
    assert(v->mp==&volume && volume.ro && !strcmp(volume.f_fstypename,"apfs"));
    ++enters;
    if (fs_error) return fs_error;
    strcpy(out,v->path);
    return 0;
}
static int vnode_lookupat(const char *s,int flags,vnode_t *out,int ctx,vnode_t start) {
    assert(start==&top && ctx==7 && flags==12 && !strcmp(s,"A.app/Info.plist"));
    ++lookups;
    if (lookup_error) return lookup_error;
    *out=&upper_node;
    ++upper_node.refs;
    return 0;
}
#include "staged.c"
static void run(int expected,int attempts,int paths) {
    enters=lookups=0;
    vnode_t out=&top;
    int rc=bindfs_vget(&overlay,123,&out,7);
    if (rc!=expected || enters!=attempts || lookups!=paths) {
        fprintf(stderr,"rc=%d expected=%d enters=%d lookups=%d\n",rc,expected,enters,lookups);
        exit(1);
    }
    assert(out==(expected==0?&upper_node:NULL));
    if(out) vnode_put(out);
    assert(!(top.refs || root_node.refs || file.refs || upper_node.refs));
}
int main(void) {
    run(0,0,1);
    file.err=ENOENT; run(0,1,1);
    root_node.err=ENOENT; run(0,2,1);
    root_node.err=0;
    file.type=1; run(0,1,1); file.type=2;
    fs_error=EIO; run(EIO,1,0); fs_error=0;
    file.err=EIO; run(EIO,0,0); file.err=ENOENT;
    volume.ro=0; run(ENOENT,0,0); volume.ro=1;
    volume.mnt_kern_flag=0; run(ENOENT,0,0); volume.mnt_kern_flag=1;
    volume.f_fstypename="bindfs"; run(ENOENT,0,0); volume.f_fstypename="apfs";
    lookup_error=ELOOP; run(ELOOP,1,1); lookup_error=0;
    matches_id=1; run(ENOENT,1,1); matches_id=12;
    lower_node=&root_node; run(ENOENT,1,1); lower_node=&file;
    file.path="/sealed/staged-other/A.app"; run(ENOENT,1,0);
    file.path="/sealed/staged/"; run(ENOENT,1,0);
    file.path="/sealed/staged//else"; run(ENOENT,1,0);
    file.path="/outside"; run(ENOENT,1,0);
    puts("PASS bindfs cold path, error, subtree, identity and reference checks");
    return 0;
}
"""


class ColdBindfs(unittest.TestCase):
    @unittest.skipUnless(CC, 'Requires a host compiler')
    def test_real_vget(self):
        desktop = (PATCHES / 'nx769j-desktop.patch').read_text(encoding='utf-8')
        start = desktop.index('+/* Adapted from UniXNU-sheng')
        body = desktop[start:desktop.index(' extern const struct vnodeopv_desc', start)]
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            source = work / 'bsd/miscfs/bindfs/bind_vfsops.c'
            source.parent.mkdir(parents=True)
            source.write_text('int previous(void) {\n\treturn 0;\n}\n\n' +
                              ''.join(line[1:]+'\n' for line in body.splitlines()
                                      if line.startswith('+')), newline='\n')
            name = 'nx769j-resident-bind-cold.patch'
            if name in (PATCHES / 'series').read_text().splitlines():
                subprocess.run(['git', 'apply', '--no-index', '--whitespace=error', '-'],
                               input=(PATCHES / name).read_text().encode(), cwd=work, check=True)
            shutil.copyfile(source, work/'staged.c')
            (work/'test.c').write_text(FIXTURE)
            exe = work/('test.exe' if os.name == 'nt' else 'test')
            subprocess.run([CC, '-Wall', '-Wextra', '-Werror', '-std=c11', '-O2',
                            'test.c', '-o', str(exe)], cwd=work, check=True)
            subprocess.run([str(exe)], cwd=work, check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
