"""Exercise the staged application admission check with bounded VFS pages."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

STORAGE = Path(__file__).resolve().parents[1] / 'package/storage'
CC = os.getenv('CC') or shutil.which('gcc') or shutil.which('clang')

HARNESS = r"""
#include <assert.h>
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#ifdef _WIN32
#define off_t int64_t
#ifndef ESTALE
#define ESTALE 116
#endif
#endif
#define NX769J_APP_DIRECTORY 1
#define NULLVP NULL
#define vfs_context_current() NULL
#define vnode_mount(v) ((v)->mp)
#define vnode_isvroot(v) ((v)==&nodes[0])
#define vnode_mountedhere(v) ((v)->covered)
#define vnode_isdir(v) ((v)->dir)
#define vnode_isreg(v) (!(v)->dir)
#define vfs_isrdonly(m) ((m)==1 && mode!=RW)
#define VATTR_INIT(a) memset(a,0,sizeof(*(a)))
#define VATTR_WANTED(a,f) ((a)->wanted=1)
#define VATTR_IS(a,f,v) ((a)->supported && (a)->f==(v))
#define CAST_USER_ADDR_T(p) ((uintptr_t)(p))
#define kalloc_type(t,f) (mode==ALLOC ? NULL : calloc(1,sizeof(t)))
#define kfree_type(t,p) free(p)
enum { DT_DIR=4, DT_REG=8, UIO_SYSSPACE=1, UIO_READ=2, FREAD=1,
    VNODE_LOOKUP_NOFOLLOW_ANY=8, VNODE_LOOKUP_NOCROSSMOUNT=2,
    VNODE_READDIR_EXTENDED=1, VNODE_READDIR_REQSEEKOFF=2 };
enum { GOOD, ALLOC, RW, OPEN, UIO, IOV, DISK, RESID, EMPTY, ZERO, SHORT, OVERRUN, MISALIGN,
    NAMELEN, EARLY_NUL, NO_NUL, SLASH, COUNT, STUCK, REGRESS, OFFSET, NO_END, CUT,
    DUPLICATE, TRUNCATED, TYPE, WRONG_ID, COVERED, CROSS, LOOKUP, ATTR, UNSUPPORTED,
    WRONG_SAFARI, NO_SAFARI, EXCESS, CLOSE, SUBOPEN, SUBREAD, SUBCLOSE, SUBATTR,
    NO_INFO, WRONG_INFO, DOUBLE_INFO, LAST };
static int mode;
typedef void *vfs_context_t;
typedef struct vnode { int refs,mp,dir,covered; uint64_t id; char name[32]; } *vnode_t;
static struct vnode nodes[55];
static vnode_t opened;
static unsigned reads, opens, lookups, live;
struct vnode_attr { int wanted,supported; uint64_t va_fileid; };
struct direntry { uint64_t d_ino,d_seekoff; uint16_t d_reclen,d_namlen; uint8_t d_type; char d_name[1024]; };
typedef struct uio { off_t at; size_t left; char *data; } *uio_t;
#define uio_offset(u) ((u)->at)
#define uio_resid(u) ((u)->left)
static uio_t uio_create(int i,off_t at,int seg,int rw) {
    assert(i==1 && seg==UIO_SYSSPACE && rw==UIO_READ && !live);
    if(mode==UIO) return NULL;
    ++live;
    uio_t u=calloc(1,sizeof(*u));
    u->at=at;
    return u;
}
static int uio_addiov(uio_t u,uintptr_t p,size_t n) {
    assert(p && !(p&7) && n>=1048);
    u->data=(char *)p; u->left=n;
    return mode==IOV ? EINVAL : 0;
}
static void uio_free(uio_t u) { assert(live==1); --live; free(u); }
static int VNOP_OPEN(vnode_t v,int flags,vfs_context_t ctx) {
    assert(!ctx && !opened && v->refs && flags==FREAD && (v==nodes || v==nodes+2));
    if(mode==OPEN || (mode==SUBOPEN && v!=nodes)) return EACCES;
    opened=v; ++opens; return 0;
}
static int VNOP_CLOSE(vnode_t v,int flags,vfs_context_t ctx) {
    assert(!ctx && opened==v && flags==FREAD && !live);
    opened=NULL;
    return mode==CLOSE || (mode==SUBCLOSE && v!=nodes) ? EIO : 0;
}
static int vnode_readdir64(vnode_t dir,uio_t u,int flags,int *end,int *count,vfs_context_t ctx) {
    assert(!ctx && dir==opened && flags==3 && u->at%17==0 && live);
    ++reads;
    if(mode==DISK || (dir!=nodes && mode==SUBREAD)) return EIO;
    if(mode==RESID) { u->left++; return 0; }
    if(mode==EMPTY) return 0;
    if(mode==SHORT) { u->left--; return 0; }
    if(mode==NO_END) {
        u->at+=17;
        struct direntry d={.d_ino=2,.d_seekoff=(uint64_t)u->at,.d_reclen=64,.d_namlen=1,.d_name="."};
        u->left-=64; *count=1;
        memcpy(u->data,&d,64);
        return 0;
    }
    int limit=dir==nodes ? (mode==CUT ? 51 : mode==EXCESS ? 53 : 52) : (mode==DOUBLE_INFO ? 2 : 1);
    int first=(int)(u->at/17);
    for(int i=first;i<limit && i<first+7;i++) {
        vnode_t v=dir==nodes ? nodes+i+1 : nodes+54;
        struct direntry d={0};
        strcpy(d.d_name,v->name);
        d.d_ino=v->id; d.d_type=v->dir ? DT_DIR : DT_REG;
        d.d_seekoff=(uint64_t)(i+1)*17;
        d.d_namlen=(uint16_t)strlen(d.d_name);
        d.d_reclen=64;
        if(i==3) {
            if(mode==ZERO) d.d_reclen=0;
            if(mode==OVERRUN) d.d_reclen=4096;
            if(mode==MISALIGN) d.d_reclen=63;
            if(mode==NAMELEN) d.d_namlen=1024;
            if(mode==EARLY_NUL) d.d_name[1]=0;
            if(mode==NO_NUL) d.d_name[d.d_namlen]='!';
            if(mode==SLASH) d.d_name[0]='/';
            if(mode==STUCK) d.d_seekoff-=17;
            if(mode==REGRESS) d.d_seekoff-=18;
            if(mode==DUPLICATE) d.d_ino=nodes[1].id;
            if(mode==TRUNCATED) d.d_ino=(uint32_t)d.d_ino;
            if(mode==TYPE) d.d_type=DT_REG;
            if(mode==WRONG_ID) d.d_ino+=999;
        }
        assert(u->left>=64);
        memcpy(u->data,&d,64); u->left-=64; u->data+=64; u->at+=17; ++*count;
    }
    *end=(first+*count==limit);
    if(mode==COUNT) ++*count;
    if(mode==OFFSET) u->at++;
    return 0;
}
static int vnode_lookupat(const char *name,int flags,vnode_t *out,vfs_context_t ctx,vnode_t dir) {
    assert(!ctx && !live && flags==10 && dir==opened && dir->refs);
    ++lookups;
    for(unsigned i=1;i<55;i++) if(!strcmp(nodes[i].name,name)) {
        assert((i==54)==(dir==nodes+2));
        if(mode==LOOKUP && i==4) return EIO;
        *out=nodes+i; ++nodes[i].refs; return 0;
    }
    return ENOENT;
}
static int vnode_getattr(vnode_t v,struct vnode_attr *a,vfs_context_t ctx) {
    assert(!ctx && v->refs && a->wanted);
    if((mode==ATTR && v==nodes+4) || (mode==SUBATTR && v==nodes+54)) return EIO;
    a->supported=mode!=UNSUPPORTED; a->va_fileid=v->id;
    return 0;
}
static void vnode_put(vnode_t v) { assert(v!=nodes && v->refs==1); --v->refs; }
#include "Nx769jAppDirectory.inc"
int main(void) {
    for(mode=GOOD;mode<LAST;mode++) {
        reads=opens=lookups=0;
        for(unsigned i=0;i<55;i++) {
            nodes[i]=(struct vnode){.refs=i==0,.mp=1,.dir=i!=54,.id=UINT64_C(0x0fffffff00080000)+i};
            snprintf(nodes[i].name,sizeof(nodes[i].name),"App%u.app",i);
        }
        if(mode!=NO_SAFARI) strcpy(nodes[2].name,"MobileSafari.app");
        nodes[2].id=UINT64_C(0x0fffffff000874e4)+(mode==WRONG_SAFARI);
        if(mode==COVERED) nodes[4].covered=1;
        if(mode==CROSS) nodes[4].mp=2;
        strcpy(nodes[54].name,mode==NO_INFO ? "Other" : "Info.plist");
        nodes[54].id=UINT64_C(0x0fffffff000874fd)+(mode==WRONG_INFO);
        int error=nx769j_app_directory(nodes);
        assert((error==0)==(mode==GOOD));
        assert(!opened && !live && nodes[0].refs==1);
        for(unsigned i=1;i<55;i++) assert(!nodes[i].refs);
        if(mode==GOOD) assert(lookups==53 && opens==2 && reads==9);
        if(mode==NO_END) assert(error==E2BIG && reads==128);
    }
}
"""


@unittest.skipUnless(CC, 'requires a C compiler')
class AppDirectory(unittest.TestCase):
    def test_admission_and_reference_balance(self):
        with tempfile.TemporaryDirectory() as work:
            exe = Path(work)/'probe.exe'
            subprocess.run([CC, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O2', '-I', STORAGE,
                            *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG', '-x', 'c', '-', '-o', exe],
                           cwd=work, input=HARNESS, text=True, check=True)
            rows = subprocess.check_output([exe], cwd=work, text=True, timeout=10).splitlines()
            self.assertEqual(rows[0], 'NX769J APPDIR bundles=52 info=1 pages=9 status=0')
            for row in rows[1:]:
                self.assertRegex(row, r'^NX769J APPDIR bundles=\d+ info=\d+ pages=\d+ status=[1-9]\d*$')


if __name__ == '__main__':
    unittest.main()
