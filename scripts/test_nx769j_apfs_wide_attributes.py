"""Check 24A446 APFS and bindfs object IDs using the selected XNU attrlist code.

Set NX769J_WIDE_XNU to a prepared resident XNU tree. Pass --volume-check
with an unmounted root image for the 52 staged bundles and Info.plist files.
"""
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import sys
import tempfile
import unittest

LINKS = runpy.run_path(str(Path(__file__).with_name("test_nx769j_apfs_links.py")))
PATCH = LINKS["ROOT"] / "package/storage/Nx769jApfsWideAttributes.patch"
CC = LINKS["CC"]


def xnu_root():
    for key in ("NX769J_WIDE_XNU", "UNIXNU_TREE", "XNU_SOURCE"):
        if os.getenv(key):
            path = Path(os.environ[key])
            if (path / "bsd/vfs/vfs_attrlist.c").is_file():
                return path
    return None


HOST = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include "apfs_lib.h"
#define BINDFSDEBUG(...)
#define BIND_ROOT_INO 2
#define BINDM_FORCE_ROOT 4
#define MNTK_PATH_FROM_ID 8
#define MAXPATHLEN 1024
#define vfs_statfs(m) (m)
#define vnode_mount(v) ((v)->mount)
#define vnode_isvroot(v) ((v)->root)
#define vnode_parent(v) ((v)->parent)
#define BINDVPTOLOWERVP(v) ((v)->lower)
#define MOUNTTOBINDMOUNT(m) (m)
#define VFSATTR_IS_ACTIVE(v,f) 1
#define VFSATTR_IS_SUPPORTED(v,f) ((v)->supported)
#define VFSATTR_SET_SUPPORTED(v,f) ((v)->supported=true)
#define VATTR_IS_ACTIVE(v,f) 1
#define VATTR_SET_SUPPORTED(v,f) ((v)->has_##f=true)
#define VATTR_IS_SUPPORTED(v,f) ((v)->has_##f)
#define VATTR_RETURN(v,f,x) do { (v)->f=(x); VATTR_SET_SUPPORTED(v,f); } while (0)
typedef struct { uint32_t capabilities[4], valid[4]; } vol_capabilities_attr_t;
struct vfs_attr { vol_capabilities_attr_t f_capabilities; bool supported; };
struct fs_id { int val[2]; };
struct mount { int bindm_flags, mnt_kern_flag; struct fs_id f_fsid; };
struct vnode {
    struct mount *mount;
    struct vnode *lower,*parent;
    int root, refs;
};
typedef struct vnode *vnode_t;
struct vnode_attr {
    uint64_t va_fileid,va_parentid,va_linkid;
    int va_vaflags;
    uint32_t va_fsid,va_uid,va_gid,va_flags;
    struct fs_id va_fsid64;
    char *va_name;
    bool has_va_linkid,has_va_parentid,has_va_fileid,has_va_fsid,has_va_fsid64,
         has_va_flags,has_va_uid,has_va_gid,has_va_name;
};
struct vnop_getattr_args { vnode_t a_vp; struct vnode_attr *a_vap; int a_context; };
static struct mount physical={.f_fsid={{19,20}}}, overlay={BINDM_FORCE_ROOT,MNTK_PATH_FROM_ID,{{23,24}}};
static struct { struct apfs_vol am_vol; struct mount *am_mp; } volume;
static struct { uint64_t an_id; struct apfs_origin *an_origins; } node;
static struct apfs_inode inode;
static struct vnode low={.mount=&physical}, top={&overlay,&low,NULL,1,0};
static struct vnode bundle={&overlay,&low,&top,0,0}, info={&overlay,&low,&bundle,0,0};
static int vnode_getwithref(vnode_t v) { assert(!v->refs); ++v->refs; return 0; }
static void vnode_put(vnode_t v) { assert(v->refs==1); --v->refs; }
#define apfs_current_origin(n,p) (*(p)=*(n)->an_origins)
#define strlcpy(dst,src,n) snprintf(dst,n,"%s",src)
static int VNOP_GETATTR(vnode_t v, struct vnode_attr *vap, int ctx) {
    assert(v==&low && v->refs && !ctx);
    __typeof__(volume) *am=&volume;
    __typeof__(node) *an=&node;
    struct apfs_inode ino=inode;
@APFS_IDS@
    return 0;
}
@BIND_IDS@
static int bindfs_vfs_getlowerattr(struct mount *m,struct vfs_attr *fsap,int ctx) {
    assert(m==&physical && !ctx);
    __typeof__(volume) *am=&volume;
@APFS_CAPS@
    return 0;
}
static vol_capabilities_attr_t via_bind(struct mount *mp) {
    struct vfs_attr vfa={0};
    struct { vnode_t bindm_lowerrootvp; } binding={&low}, *bind_mp=&binding;
    int ctx=0;
    vol_capabilities_attr_t capabilities;
@BIND_CAPS@
    return capabilities;
}
typedef struct { uint32_t fid_objno,fid_generation; } fsobj_id_t;
struct attrlist { unsigned commonattr; };
struct attrblock { char *base,*fixedcursor; size_t allocated; struct attrlist actual; };
@PACK8@
static void pack(struct vnode_attr *vap,uint64_t out[5],size_t bytes) {
    struct attrblock block={.base=(char *)out,.fixedcursor=(char *)out,.allocated=bytes},*abp=&block;
    struct attrlist wanted={ATTR_CMN_OBJID|ATTR_CMN_OBJPERMANENTID|ATTR_CMN_PAROBJID|
        ATTR_CMN_FILEID|ATTR_CMN_PARENTID}, *alp=&wanted;
@LEGACY_IDS@
@FILE_IDS@
    assert(block.actual.commonattr==wanted.commonattr);
    assert(block.fixedcursor-block.base==(ptrdiff_t)bytes);
}
static uint64_t wire(uint64_t id) { return WIDE ? id : (uint32_t)id; }
static bool check(vnode_t vp,uint64_t id,uint64_t parent,struct apfs_origin *link) {
    struct vnode_attr va={.va_vaflags=VA_REALFSID};
    node.an_id=id; node.an_origins=link; inode.parent_id=parent;
    struct vnop_getattr_args args={vp,&va,0};
    assert(!bindfs_getattr(&args) && !low.refs);
    assert(va.va_vaflags==(VA_REALFSID | (WIDE ? VA_64BITOBJIDS : 0)));
    assert(va.va_fsid==23 && va.va_fsid64.val[0]==23 && va.va_fsid64.val[1]==24);
    assert(va.has_va_fileid && va.has_va_linkid && va.has_va_parentid);
    uint64_t file=vp==&top ? 2 : id;
    uint64_t obj=link ? link->link : file;
    uint64_t par=vp==&info ? (link ? link->parent : parent) : 2;
    uint64_t out[5]={0};
    pack(&va,out,sizeof(out));
    assert(out[0]==wire(obj) && out[1]==wire(obj) && out[2]==wire(par));
    assert(out[3]==file && out[4]==par);
    bool truncated=out[0]!=obj;
    va.has_va_linkid=false;
    memset(out,0,sizeof(out));
    pack(&va,out,24);
    assert(out[0]==wire(file) && out[1]==wire(file) && out[2]==wire(par) && !out[3] && !out[4]);
    return truncated;
}
static void unit(void) {
    volume.am_mp=&physical;
    const unsigned f=VOL_CAPABILITIES_FORMAT;
    const unsigned wide=VOL_CAP_FMT_64BIT_OBJECT_IDS;
    const unsigned persistent=VOL_CAP_FMT_PERSISTENTOBJECTIDS|VOL_CAP_FMT_PATH_FROM_ID;
    struct vfs_attr lower={0};
    assert(!bindfs_vfs_getlowerattr(&physical,&lower,0) && lower.supported);
    vol_capabilities_attr_t cap=via_bind(&overlay);
    assert((lower.f_capabilities.capabilities[f]&wide)==(WIDE ? wide : 0));
    assert((lower.f_capabilities.valid[f]&wide)==(WIDE ? wide : 0));
    assert(cap.capabilities[f]==(lower.f_capabilities.capabilities[f]|VOL_CAP_FMT_HIDDEN_FILES));
    assert(cap.valid[f]==(lower.f_capabilities.valid[f]|VOL_CAP_FMT_HIDDEN_FILES));
    assert((cap.capabilities[f]&cap.valid[f]&persistent)==persistent);
    overlay.mnt_kern_flag=0;
    cap=via_bind(&overlay);
    assert(!(cap.capabilities[f]&persistent) && !(cap.valid[f]&persistent));
    overlay.mnt_kern_flag=MNTK_PATH_FROM_ID;
    const uint64_t file=UINT64_C(0x0fffffff000874fd), dir=UINT64_C(0x0fffffff000874e4);
    struct apfs_origin link={.parent=dir+19,.link=file+100};
    check(&top,dir-10,2,NULL);
    check(&bundle,dir,dir-10,NULL);
    check(&info,file,dir,NULL);
    check(&info,file,dir,&link);
    check(&info,7,6,NULL);
}

#ifdef CHECK_VOLUME
static int disk(void *ctx,uint64_t off,void *out,size_t n) {
    return pread(*(int *)ctx,out,n,off)==(ssize_t)n ? 0 : EIO;
}
static struct { char name[256]; uint64_t id; } apps[52];
static unsigned used;
static int collect(void *ctx,const char *name,size_t n,uint64_t id,uint8_t type) {
    (void)ctx;
    if (n<5 || memcmp(name+n-4,".app",4)) return 0;
    assert(used<52 && n<sizeof(apps[0].name) && type==APFS_DT_DIR && id>UINT32_MAX);
    for(unsigned i=0;i<used;i++) assert(apps[i].id!=id);
    memcpy(apps[used].name,name,n);
    apps[used++].id=id;
    return 0;
}
static void scan(const char *path) {
    int fd=open(path,O_RDONLY|O_NOFOLLOW);
    struct stat st;
    assert(fd>=0 && !fstat(fd,&st) && S_ISREG(st.st_mode));
    struct apfs_dev dev={&fd,st.st_size,disk,disk,NULL};
    struct apfs_nx nx;
    struct apfs_vol *vol=&volume.am_vol;
    assert(!apfs_nx_open(&nx,&dev) && !apfs_vol_open(&nx,0,vol));
    const uint8_t uuid[]={0xe3,0xf4,0xae,0xd0,0x44,0x54,0x4d,0x5b,0x83,0x3c,0xe2,0x7e,0x99,0xc4,0xf6,0x7b};
    assert(!memcmp(vol->volume_uuid,uuid,sizeof(uuid)));
    uint64_t root,id,leaf;
    uint8_t type;
    assert(!apfs_path_lookup(vol,"/private/var/staged_system_apps",&root,&type) && type==APFS_DT_DIR);
    assert(!apfs_readdir(vol,root,collect,NULL) && used==52);
    unsigned safari=0, truncated=0;
    for (unsigned i=0;i<used;i++) {
        assert(!apfs_lookup(vol,root,apps[i].name,strlen(apps[i].name),&id,&type));
        assert(id==apps[i].id && type==APFS_DT_DIR);
        assert(!apfs_inode_get(vol,id,&inode) && inode.parent_id==root);
        truncated+=check(&bundle,id,root,NULL);
        assert(!apfs_lookup(vol,id,"Info.plist",10,&leaf,&type));
        assert(leaf>UINT32_MAX && type==APFS_DT_REG);
        assert(!apfs_inode_get(vol,leaf,&inode) && inode.parent_id==id);
        truncated+=check(&info,leaf,id,NULL);
        if (!strcmp(apps[i].name,"MobileSafari.app")) {
            assert(id==UINT64_C(0x0fffffff000874e4) && leaf==UINT64_C(0x0fffffff000874fd));
            ++safari;
        }
    }
    assert(safari==1);
    apfs_nx_close(&nx);
    close(fd);
    assert(truncated==(WIDE ? 0u : 2*used));
    printf("24A446 bundles=%u info=%u legacy_object_ids_truncated=%u\n",used,used,truncated);
}
#endif
int main(int argc,char **argv) {
    unit();
#ifdef CHECK_VOLUME
    assert(argc==2);
    scan(argv[1]);
#else
    (void)argc; (void)argv;
#endif
    puts(WIDE ? "PASS wide APFS and bindfs attrlist" : "PASS reproduced prior truncation");
}
"""


def harness(dest, tree):
    section = LINKS["section"]
    bsd = tree / 'bsd'
    fmt = (bsd/'vfs/vfs_attrlist.c').read_text()
    lower = (dest/'apfs_vnops.c').read_text()
    upper = (bsd/'miscfs/bindfs/bind_vnops.c').read_text()
    caps = (dest/'apfs_vfsops.c').read_text()
    bind = (bsd/'miscfs/bindfs/bind_vfsops.c').read_text()
    code = HOST
    sections = {
        'APFS_IDS': (lower, '\tVATTR_RETURN(vap, va_flags, ino.bsd_flags);', '\tVATTR_RETURN(vap, va_filerev,'),
        'APFS_CAPS': (caps, '\tif (VFSATTR_IS_ACTIVE(fsap, f_capabilities)) {',
                      '\tif (VFSATTR_IS_ACTIVE(fsap, f_vol_name))'),
        'BIND_CAPS': (bind, '\t/* Set default capabilities in case',
                      '\tif (VFSATTR_IS_ACTIVE(vfap, f_create_time))'),
        'PACK8': (fmt, '#define ATTR_PACK8(', '#define ATTR_PACK('),
        'LEGACY_IDS': (fmt, '\tif (alp->commonattr & ATTR_CMN_OBJID) {\n\t\t/*\n\t\t * Carbon',
                       '\tif (alp->commonattr & ATTR_CMN_SCRIPT)'),
        'FILE_IDS': (fmt, '\tif (alp->commonattr & ATTR_CMN_FILEID) {\n\t\tATTR_PACK8((*abp), vap->va_fileid)',
                     '\tif (alp->commonattr & ATTR_CMN_FULLPATH)'),
    }
    # R130 and R281 have different functions immediately after bindfs_getattr.
    start = upper.index('static int\nbindfs_getattr(')
    code = code.replace('@BIND_IDS@', upper[start:upper.index('\n}', start) + 2])
    for name, args in sections.items():
        code = code.replace('@'+name+'@', section(*args))
    # Take the bit positions from the same kernel that supplies the packer.
    headers = (bsd/'sys/attr.h').read_text() + '\n' + (bsd/'sys/vnode.h').read_text()
    defs = dict(re.findall(r'^#define[ \t]+(\w+)[ \t]+(0x[0-9a-fA-F]+|\d+)\b', headers, re.M))
    names = set(re.findall(r'\b(?:VOL_CAP\w+|ATTR_CMN_\w+|VA_64BITOBJIDS|VA_REALFSID)\b', code))
    return ''.join(f'#define {name} {defs[name]}\n' for name in sorted(names)) + code


def exercise(tree, image=None):
    with tempfile.TemporaryDirectory() as tmp:
        dest = LINKS['stage'](Path(tmp))
        wide = 'VA_64BITOBJIDS' in (dest/'apfs_vnops.c').read_text()
        if wide:
            apply_patch(dest, reverse=True)
        for expected in (0, 1):
            if expected:
                apply_patch(dest)
            src = dest/'attrs.c'
            src.write_text(harness(dest, tree), encoding='utf-8')
            exe = dest/'attrs.exe'
            flags = ['-DCHECK_VOLUME=1'] if image else []
            extra = [dest/'apfs_lib.c', dest/'apfs_zbitmap.c', '-l:libdeflate.so.0', '-lz', '-lcrypto'] if image else []
            subprocess.run([CC, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                            '-Wno-sign-compare', '-O2', *shlex.split(os.getenv('CFLAGS', '')),
                            '-UNDEBUG', f'-DWIDE={expected}', *flags, src, *extra, '-o', exe], check=True)
            subprocess.run([exe, *([image] if image else [])], cwd=dest, timeout=120, check=True)


def apply_patch(dest, reverse=False):
    subprocess.run(['git', 'apply', '--no-index', '--whitespace=error',
                    *(['--reverse'] if reverse else []), '-'], cwd=dest,
                   input=PATCH.read_bytes(), check=True)


class WideAttributes(unittest.TestCase):
    def test_patch_scope(self):
        lines = PATCH.read_text().splitlines()
        added = [s[1:].strip() for s in lines if s.startswith('+') and not s.startswith('+++')]
        self.assertCountEqual(added, ['VOL_CAP_FMT_64BIT_OBJECT_IDS |'] * 2 +
                              ['vap->va_vaflags |= VA_64BITOBJIDS;'])
        self.assertFalse(any(s.startswith('-') and not s.startswith('---') for s in lines))

    @unittest.skipUnless(CC and xnu_root(), 'requires CC and NX769J_WIDE_XNU')
    def test_bindfs_attrlist(self):
        exercise(xnu_root())


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--volume-check':
        image = Path(sys.argv[2])
        if not CC or not xnu_root() or not image.is_file() or image.is_symlink():
            raise ValueError('supply CC, NX769J_WIDE_XNU and an unmounted regular 24A446 image')
        exercise(xnu_root(), image.absolute())
    else:
        unittest.main()
