"""Compile bindfs readdir with a bounded host uio and a real or modeled XNU dispatcher.

NX769J_BIND_XNU selects the prepared 24A446 tree before the bindfs patch.
NX769J_BIND_CANDIDATE optionally checks the final replay byte for byte.
"""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

PATCH = Path(__file__).resolve().parents[1] / 'patches/xnu-12377/nx769j-resident-bind-readdir.patch'
REL = Path('bsd/miscfs/bindfs/bind_vnops.c')
CC = os.getenv("CC") or shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")

HARNESS = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#define MIN(a,b) ((a)<(b)?(a):(b))
#define BINDFSDEBUG(...)
#define BIND_ROOT_INO 2
#define VNODE_READDIR_EXTENDED 1
#define VNODE_READDIR_REQSEEKOFF 2
#define VNODE_READDIR_SEEKOFF32 4
#define VNODE_READDIR_NAMEMAX 8
#define VFC_VFSREADDIR_EXTENDED 32
#define MNTK_DENY_READDIREXT 0x200
#define __DARWIN_MAXNAMLEN 255
#define MAXPATHLEN 1024
#define UIO_SYSSPACE 1
#define UIO_READ 1
#define Z_WAITOK 1
#define Z_ZERO 2
#define bzero(d,n) memset((d),0,(n))
#define bcopy(s,d,n) memcpy((d),(s),(n))
typedef size_t user_size_t;
typedef int64_t user_ssize_t;
typedef char *caddr_t;
typedef int errno_t;
typedef int vfs_context_t;
struct dirent { uint32_t d_ino; uint16_t d_reclen; uint8_t d_type,d_namlen; char d_name[256]; };
struct direntry { uint64_t d_ino,d_seekoff; uint16_t d_reclen,d_namlen; uint8_t d_type; char d_name[1024]; };
struct vfstable { int vfc_vfsflags; };
struct mount { struct vfstable *mnt_vtable; int mnt_kern_flag; struct {const char *f_mntonname;} mnt_vfsstat; };
typedef struct mount *mount_t;
struct vnode { int root, refs; struct vnode *parent; mount_t v_mount; const char *v_name; };
typedef struct vnode *vnode_t;
struct uio { int64_t uio_offset, left; char *cursor; };
typedef struct uio *uio_t;
struct vnop_readdir_args {
    vnode_t a_vp;
    uio_t a_uio;
    int a_flags, *a_eofflag, *a_numdirent;
    int a_context;
};
static struct vfstable table={VFC_VFSREADDIR_EXTENDED};
static struct mount mp={&table,0,{"/stage"}};
static struct vnode lower={0,0,NULL,&mp,"stage"}, root={.root=1}, child={.parent=&root}, deep={.parent=&child};
enum { NORMAL, GETFAIL, NOBUF, NOUIO, BADIOV, IOERROR, SHORT, ZERO, OVER, LONGNAME, NONUL, BAD_ALIGNMENT, BADRESID, FAULT };
static int mode, calls, lastflags, buffers, uios;
static int64_t lower_capacity;
#define BINDVPTOLOWERVP(v) (&lower)
#define vnode_parent(v) ((v)->parent)
#define vnode_mount(v) ((v)->v_mount)
#define vnode_isvroot(v) ((v)->root)
#define vfs_statfs(m) (&(m)->mnt_vfsstat)
#define uio_offset(u) ((u)->uio_offset)
#define uio_resid(u) ((u)->left)
#define uio_setoffset(u,o) ((u)->uio_offset=(o))
static vnode_t vnode_getparent(vnode_t v) {
    if (v->parent) ++v->parent->refs;
    return v->parent;
}
static int vnode_getwithref(vnode_t v) {
    if (mode==GETFAIL) return ENOENT;
    ++v->refs; return 0;
}
static void vnode_put(vnode_t v) { assert(v && --v->refs==0); }
static void *allocate(size_t n) {
    assert(n && n<=32768);
    if (mode==NOBUF) return NULL;
    ++buffers; return calloc(1,n);
}
#define kalloc_data(n,f) allocate(n)
#define kalloc_type(t,f) allocate(sizeof(t))
#define kfree_data(p,n) do {assert(p); --buffers; free(p);} while(0)
#define kfree_type(t,p) kfree_data(p,sizeof(t))
static uio_t uio_create(int n,int64_t offset,int space,int rw) {
    assert(n==1 && space==UIO_SYSSPACE && rw==UIO_READ);
    if (mode==NOUIO) return NULL;
    ++uios; uio_t u=calloc(1,sizeof(*u)); u->uio_offset=offset; return u;
}
static void uio_free(uio_t u) { assert(u); --uios; free(u); }
static int uio_addiov(uio_t u,uintptr_t addr,size_t n) {
    if (mode==BADIOV) return -1;
    u->cursor=(char *)addr; u->left=n; return 0;
}
static int uiomove(char *src,int n,uio_t u) {
    assert(n>=0 && n<=u->left);
    if (mode==FAULT) { u->uio_offset++; return EFAULT; }
    memcpy(u->cursor,src,n); u->cursor+=n; u->left-=n; u->uio_offset+=n; return 0;
}
static int VNOP_READDIR(vnode_t v,uio_t u,int flags,int *eof,int *count,int ctx) {
    assert(v==&lower && v->refs==1 && ctx==17);
    ++calls; lastflags=flags; lower_capacity=u->left;
    bool ext=flags&VNODE_READDIR_EXTENDED;
    if (ext) assert(table.vfc_vfsflags && !mp.mnt_kern_flag);
    if (mode==IOERROR) return EIO;
    if (mode==BADRESID) { u->left=-1; return 0; }
    char *base=u->cursor;
    int i=(int)(u->uio_offset/101), n=0;
    const char *names[]={".","..",".x","App.app"};
    for (;i<4;i++) {
        unsigned len=(unsigned)strlen(names[i]);
        unsigned size=ext ? 32 : (len>3 ? 16 : 12);
        if (u->left<size) { if (!n) return EINVAL; break; }
        memset(u->cursor,0,size);
        if (ext) {
            struct direntry *e=(void *)u->cursor;
            e->d_ino=0x100000063ULL+i; e->d_type=4; e->d_namlen=len;
            e->d_reclen=size; e->d_seekoff=(i+1)*101; strcpy(e->d_name,names[i]);
        } else {
            struct dirent *e=(void *)u->cursor;
            e->d_ino=99+i; e->d_type=4; e->d_namlen=len;
            e->d_reclen=size; strcpy(e->d_name,names[i]);
        }
        u->cursor+=size; u->left-=size; u->uio_offset=(i+1)*101; ++n;
    }
    if (eof) *eof=i==4;
    if (count) *count=n;
    if (mode>=SHORT && mode<=BAD_ALIGNMENT) {
        if (mode==SHORT) u->left=lower_capacity-2;
#define BAD(t) do { struct t *d=(void *)base; \
 if (mode==ZERO) d->d_reclen=0; \
 if (mode==OVER) d->d_reclen=(uint16_t)(lower_capacity+1); \
 if (mode==LONGNAME) d->d_namlen=250; \
 if (mode==NONUL) d->d_name[1]='!'; \
 if (mode==BAD_ALIGNMENT) d->d_reclen--; } while (0)
        if (ext) BAD(direntry); else BAD(dirent);
    }
    return 0;
}
#include "dispatcher.inc"
#undef DIRENT_END
#undef DIRENT_LEN
#include "bind.inc"

static _Alignas(8) char bytes[65536];
static int eof, count;
static struct uio output;
static int run(vnode_t v,int flags,int64_t offset,int size,int fault) {
    mode=fault; calls=0; eof=count=0; lastflags=-1;
    memset(bytes,0,sizeof(bytes));
    output=(struct uio){offset,size,bytes};
    struct vnop_readdir_args req={v,&output,flags,&eof,&count,17};
    int err=bindfs_readdir(&req);
    assert(!root.refs && !child.refs && !deep.refs && !lower.refs && !buffers && !uios);
    if (err) assert(output.uio_offset==offset);
    return err;
}
int main(void) {
    (void)vnode_getparent;
    const int flags=VNODE_READDIR_EXTENDED|VNODE_READDIR_REQSEEKOFF|VNODE_READDIR_SEEKOFF32|VNODE_READDIR_NAMEMAX;
    assert(!run(&root,flags,0,64,NORMAL));
    assert(calls==1 && lastflags==flags && count==2 && !eof && output.uio_offset==202 && !output.left);
    struct direntry *dot=(void *)bytes,*dotdot=(void *)(bytes+32);
    assert(dot->d_ino==2 && dotdot->d_ino==2 && dot->d_seekoff==101 && dotdot->d_seekoff==202);
    assert(!run(&root,flags,202,64,NORMAL) && eof && count==2 && output.uio_offset==404);
    assert(dot->d_ino==0x100000065ULL && dotdot->d_ino==0x100000066ULL && dotdot->d_seekoff==404);
    assert(!run(&root,flags,404,64,NORMAL) && eof && !count && output.left==64);
    assert(!run(&child,1,0,sizeof(bytes),NORMAL) && lower_capacity==32768 && count==4);
    assert(dot->d_ino==0x100000063ULL && dotdot->d_ino==2);
    assert(!run(&deep,flags,0,128,NORMAL) && lastflags==flags && dotdot->d_ino==0x100000064ULL);
    assert(!run(&root,0,0,24,NORMAL) && lastflags==0 && output.uio_offset==202);
    assert(((struct dirent *)(void *)bytes)->d_ino==2 && ((struct dirent *)(void *)(bytes+12))->d_ino==2);
    assert(!run(&child,0,0,24,NORMAL) && ((struct dirent *)(void *)bytes)->d_ino==99);
    assert(!run(&deep,0,0,24,NORMAL) && ((struct dirent *)(void *)(bytes+12))->d_ino==100);
    assert(run(&root,2,0,64,NORMAL)==EINVAL && !calls);
    assert(run(&root,1,0,20,NORMAL)==EINVAL);
    assert(run(&root,1,0,0,NORMAL)==EINVAL && !calls);
    assert(run(&child,1,0,64,GETFAIL)==ENOENT);
    assert(run(&child,1,0,64,NOBUF)==ENOMEM);
    assert(run(&child,1,0,64,NOUIO)==ENOMEM);
    assert(run(&child,1,0,64,BADIOV)==EINVAL);
    assert(run(&child,1,101,64,FAULT)==EFAULT);
    for (int ext=0;ext<2;ext++) {
        for (int f=IOERROR;f<=BADRESID;f++) {
            assert(run(&child,ext,0,128,f)==EIO);
            assert(output.left==128 && !count && !eof);
        }
    }
    for (int deny=0;deny<=1;deny++) {
        table.vfc_vfsflags=deny ? VFC_VFSREADDIR_EXTENDED : 0;
        mp.mnt_kern_flag=deny ? MNTK_DENY_READDIREXT : 0;
        assert(!run(&root,1,0,128,NORMAL) && !lastflags && count==3 && !eof && output.uio_offset==303);
        assert(dot->d_ino==2 && dotdot->d_ino==2 && !dot->d_seekoff);
        assert(!run(&root,1,303,64,NORMAL) && !lastflags && count==1 && eof && output.uio_offset==404);
        assert(!run(&deep,1,0,128,NORMAL) && !lastflags && dot->d_ino==99);
        assert(run(&root,flags,0,128,NORMAL)==ENOTSUP && !calls);
        assert(run(&deep,flags,0,128,NORMAL)==ENOTSUP && !calls);
    }
    puts("PASS bindfs 32/64-bit entries, cookies, fallback, dot inodes and cleanup");
}
"""

# Native XNU is selected with NX769J_BIND_XNU. The portable fallback
# models only the short names in the mock lower directory above.
DISPATCH = r"""
static int vnode_readdir64(vnode_t v,uio_t u,int flags,int *eof,int *num,int ctx) {
    if (table.vfc_vfsflags && !mp.mnt_kern_flag)
        return VNOP_READDIR(v,u,flags,eof,num,ctx);
    _Alignas(8) char buf[128]={0};
    struct uio tmp={u->uio_offset,3*u->left/8,buf};
    int err=VNOP_READDIR(v,&tmp,0,eof,num,ctx);
    for (char *p=buf; !err && p<tmp.cursor;) {
        struct dirent *d=(void *)p;
        struct direntry out={.d_ino=d->d_ino,.d_type=d->d_type,.d_namlen=d->d_namlen,.d_reclen=32};
        strcpy(out.d_name,d->d_name);
        err=uiomove((char *)&out,32,u);
        p+=d->d_reclen;
    }
    if (!err) u->uio_offset=tmp.uio_offset;
    return err;
}
"""


class BindReaddir(unittest.TestCase):
    @unittest.skipUnless(CC, 'Requires a host C compiler')
    def test_readdir(self):
        tree = os.getenv('NX769J_BIND_XNU')
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            source = work / REL
            source.parent.mkdir(parents=True)
            dispatcher = DISPATCH
            if tree:
                shutil.copyfile(Path(tree) / REL, source)
                text = (Path(tree) / 'bsd/vfs/vfs_syscalls.c').read_text()
                dispatcher = text[text.index('/* Get direntry length padded'):text.index('#define GETDIRENTRIES_MAXBUFSIZE')]
            else:
                hunk = PATCH.read_text().split('@@\n', 1)[1]
                source.write_text(''.join(line[1:] for line in hunk.splitlines(keepends=True)
                                          if line.startswith((' ', '-'))), newline='\n')
            if PATCH.exists():
                subprocess.run(['git', 'apply', '--no-index', '--whitespace=error', '-'],
                               input=PATCH.read_bytes(), cwd=work, check=True)
            replay = source.read_text()
            final = os.getenv('NX769J_BIND_CANDIDATE')
            if tree and final:
                self.assertEqual((Path(final) / REL).read_text(), replay)
            begin = replay.index('/* Get dirent length padded') if '/* Get dirent length padded' in replay else replay.index('/* Bindfs')
            end = replay.index('static int\nbindfs_readlink', begin)
            (work / 'bind.inc').write_text(replay[begin:end])
            (work / 'dispatcher.inc').write_text(dispatcher)
            (work / 'check.c').write_text(HARNESS)
            exe = work / ('check.exe' if os.name == 'nt' else 'check')
            subprocess.run([CC, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                            *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG',
                            'check.c', '-o', str(exe)], cwd=work, check=True)
            subprocess.run([str(exe)], cwd=work, check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
