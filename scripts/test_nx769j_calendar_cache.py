"""Run the Calendar cache C policy against an in-memory, reference-counted VFS.

Set NX769J_CALENDAR_ROLLBACK to R295's rollback directory to exercise the
original pins. Only the three short, single-extent payloads pass through stdin.
Without it the same functions run with deterministic test data and test pins.
"""
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
INC = ROOT / 'package/storage/Nx769jCalendarCache.inc'
CC = os.getenv('CC') or shutil.which('cc') or shutil.which('clang')
ENABLED = ('NX769J_HFS_SHADOW', 'NX769J_HFS_BV4', 'NX769J_APFS_APP_ALIAS')
EXCLUDED = ('NX769J_HFS_SESSION_TRIAL', 'NX769J_HFS_LS_REBUILD', 'NX769J_HFS_LS_ARCHIVE',
            'NX769J_HFS_PERSONA_ARCHIVE', 'NX769J_HFS_EXPLICIT_D', 'NX769J_HFS_16G',
            'NX_HFS_HOST_GEOMETRY', 'NX769J_LS_R281_SLOT', 'NX769J_HFS_BV4_PROBE')
STANDALONE = (*ENABLED, 'NX769J_CALENDAR_CACHE')
REFRESH = (*ENABLED, 'NX769J_WIDGET_REFRESH', 'NX769J_WIDGET_LS_SHADOW',
           'NX769J_HFS_SHADOW_GROW', 'NX769J_D94_RUNTIME', 'NX769J_RESIDENT_IO',
           'NX769J_HFS_PREBOOT', 'NX769J_APP_DIRECTORY')
CHUNK = 512 << 20
PIECES = (
    (170263, 18744, '2809bb58c4c0d028c1ef0bb96dfcf3176ad4352d351507c0bbfc04e3011080a2'),
    (646113, 19864, '8ddd8dfc78a09ed9efcf242ec1795356f7d2f848a0291c1a3f32c3d5b9289166'),
    (476382, 19864, 'e89d989c2eb383e0cbeac7a04de52e18c1d3e3f4c46e67b12f51d1589fef3700'),
)


def fixture(folder=None):
    source = INC.read_text(encoding='utf-8')
    blobs = []
    for block, size, digest in PIECES:
        if folder is not None:
            i, pos = divmod(block * 4096, CHUNK)
            path = folder / f'backup-{i:02d}' / 'data.bin'
            if (i >= 6 or pos+size > CHUNK or path.is_symlink() or
                    not path.is_file() or path.stat().st_size != CHUNK):
                raise ValueError('Unexpected R295 chunk')
            with path.open('rb') as f:
                f.seek(pos)
                blob = f.read(size)
            if len(blob) != size or hashlib.sha256(blob).hexdigest() != digest:
                raise ValueError('R295 Calendar slice mismatch')
        else:
            blob = bytes((i*31 + i//4096 + block) & 255 for i in range(size))
            # Substitute only test digests in memory. All C checks, offsets,
            # buffer handling and SHA-256 operations stay unchanged.
            pattern = r',\s*'.join(f'0x{x:02x}' for x in bytes.fromhex(digest))
            replacement = ','.join(f'0x{x:02x}' for x in hashlib.sha256(blob).digest())
            source, matches = re.subn(pattern, replacement, source)
            if matches != 1:
                raise ValueError('Expected one production Calendar pin')
        blobs.append(blob)
    return source, b''.join(blobs)


VFS = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/time.h>
#include <openssl/sha.h>
#ifndef EAUTH
#define EAUTH EACCES
#endif
#ifndef ESTALE
#define ESTALE 116
#endif
#define MIN(a,b) ((a)<(b)?(a):(b))
#define KIND "com.apple.CalendarWidget.CalendarUpNextWidget"
#define SAVED ".nx769j-" KIND
enum { MNT_JOURNALED=1, UIO_READ=2, UIO_SYSSPACE=3, Z_WAITOK=4 };
typedef int proc_t, vfs_context_t;
typedef uintptr_t user_addr_t;
typedef char *caddr_t;
typedef struct mount { const char *f_fstypename; int flags; bool ro; } *mount_t;
struct vnode_attr {
    uint64_t va_fileid, va_parentid, va_data_size, va_linkid;
    uint32_t va_uid, va_gid, va_nchildren, va_nlink, wanted, supported;
};
enum { A_va_fileid=1, A_va_parentid=2, A_va_data_size=4, A_va_uid=8, A_va_gid=16,
       A_va_nchildren=32, A_va_nlink=64, A_va_linkid=128 };
#define VATTR_INIT(a) memset(a,0,sizeof(*(a)))
#define VATTR_WANTED(a,k) ((a)->wanted |= A_##k)
#define VATTR_IS(a,k,x) (((a)->supported & A_##k) && (a)->k == (x))
typedef struct node {
    mount_t mp;
    struct vnode_attr attrs;
    bool directory, root, covered, stream;
    unsigned refs;
} *vnode_t;
#define NULLVP NULL
#define vfs_context_current() 9
#define vfs_context_ucred(ctx) ((ctx)+1)
#define vfs_context_proc(ctx) ((ctx)+2)
#define vfs_isrdonly(mp) ((mp)->ro)
#define vfs_statfs(mp) (mp)
#define vfs_flags(mp) ((mp)->flags)
#define vnode_isreg(v) (!(v)->directory)
#define vnode_isdir(v) ((v)->directory)
#define vnode_isvroot(v) ((v)->root)
#define vnode_isnamedstream(v) ((v)->stream)
#define vnode_mount(v) ((v)->mp)
#define vnode_mountedhere(v) ((v)->covered)
static const uint32_t parent_ids[]={26897,30368}, dir_ids[]={26898,30369};
static const uint32_t file_ids[]={29447,53538,30374}, sizes[]={18744,19864,19864};
static struct mount volume, foreign;
static struct node parents[2], dirs[2], files[3], other;
static unsigned char pieces[3][19864], scratch[4096];
static int64_t utc;
static unsigned acquired, released, probes, attempted, mask, reads, bytes, tested;
static unsigned offline, missing, attr_error, occupied, rename_error, collision, close_error;
static unsigned bad_after, lost_after, short_at, io_at, corrupt_at, lookup_error;
static bool oom, allocated;
#ifdef NX769J_WIDGET_REFRESH
static struct node root,cache,stores[2];
struct nx_widget_store { const char *name,*saved; uint32_t id; };
static const struct nx_widget_store nx_widget_stores[]={
    {"main",".nx769j-widget-main",53739},{"system",".nx769j-widget-system",43754}
};
static unsigned original_ls,saved_ls,wrong_ls,reverse_count,reverse_order,open_count,bound_count;
static unsigned fail_open,fail_bind,fail_hold,fail_copy,copies,late_failure,rollback_error;
static unsigned bad_root,deny,read_index,revoked,drift_ls;
static bool grow,physical;
static vnode_t opened;
static char area[4096];
#endif
static void microtime(struct timeval *tv) { tv->tv_sec=utc; tv->tv_usec=0; }
int nx769j_hfs_shadow_active(void) { return ++probes != offline; }
static void *kalloc_data(unsigned n, int flags) {
    assert(!allocated && n==4096 && flags==Z_WAITOK);
    if (oom) return NULL;
    allocated=true;
    return scratch;
}
static void kfree_data(void *p, unsigned n) {
    assert(allocated && p==scratch && n==4096);
    allocated=false;
}
static int take(vnode_t v, vnode_t *out) {
    assert(!*out);
    v->refs++; acquired++; *out=v;
    return 0;
}
static void vnode_put(vnode_t v) {
    assert(v && v->refs);
    --v->refs; ++released;
}
static int VFS_VGET(mount_t mp, unsigned id, vnode_t *out, vfs_context_t ctx) {
    assert(mp==&volume && ctx==9 && probes && offline!=1);
    if (missing==id) return ENOENT;
    for (unsigned i=0;i<2;++i) if (id==parent_ids[i]) return take(&parents[i],out);
    for (unsigned i=0;i<3;++i) if (id==file_ids[i]) return take(&files[i],out);
    abort();
}
static int vnode_getattr(vnode_t v, struct vnode_attr *a, vfs_context_t ctx) {
    assert(ctx==9 && v->refs);
    if (attr_error && v->attrs.va_fileid==attr_error) return EIO;
    uint32_t wanted=a->wanted;
    *a=v->attrs;
    a->supported &= wanted;
    return 0;
}
/* Model the existing no-follow, same-mount child lookup. */
static int nx769j_ram_child(vnode_t parent, const char *name, bool directory, vnode_t *out) {
#ifdef NX769J_WIDGET_REFRESH
    if (parent==&cache) {
        assert(!directory && cache.refs);
        for (unsigned i=0;i<2;++i)
            if (!strcmp(name,nx_widget_stores[i].saved))
                return (saved_ls & (1u<<i)) ? take(stores+i,out) : ENOENT;
        abort();
    }
#endif
    assert(parent->refs && directory && (parent==parents || parent==parents+1));
    unsigned i=(unsigned)(parent-parents);
    vnode_t entry=&dirs[i];
    if (!strcmp(name,KIND)) {
        if (lookup_error==i+1) return EIO;
        if (mask & (1u<<i)) return ENOENT;
    } else {
        assert(!strcmp(name,SAVED));
        if (!(mask & (1u<<i))) {
            if (occupied!=i+1) return ENOENT;
            entry=&other;
        } else {
            if (lost_after==i+1) return ENOENT;
            if (bad_after==i+1) entry=&other;
        }
    }
    if (entry->root || entry->covered || entry->mp!=parent->mp) return EXDEV;
    return entry->directory ? take(entry,out) : EINVAL;
}
static int vn_rdwr(int op, vnode_t v, caddr_t dst, unsigned n, unsigned off, int space,
                   int flags, int cred, int *resid, int proc) {
    assert(op==UIO_READ && space==UIO_SYSSPACE && !flags && cred==10 && proc==11);
    assert(allocated && (void *)dst==scratch && v->refs && v>=files && v<files+3);
    unsigned i=(unsigned)(v-files);
#ifdef NX769J_WIDGET_REFRESH
    if (!off && !i) read_index=0;
    assert(off==(read_index%5)*4096 && i==read_index/5);
    ++read_index;
#else
    assert(off==(reads%5)*4096 && i==reads/5);
#endif
    assert(off<sizes[i] && n==MIN(4096u,sizes[i]-off));
    ++reads;
    if (reads==io_at) return EIO;
    memcpy(dst,pieces[i]+off,n);
    if (reads==corrupt_at) dst[n-1]^=1;
    *resid=reads==short_at;
    bytes+=n;
    return 0;
}
#ifndef NX769J_WIDGET_REFRESH
static int nx769j_move_exclusive(proc_t p, user_addr_t area, vnode_t parent,
                                 const char *name, int *closed) {
    unsigned i=attempted++;
    assert(i<2 && p==11 && area==0x1234 && parent==&parents[i] && !strcmp(name,KIND));
    assert(!allocated && reads==15 && bytes==58472 && probes==i+2 && probes!=offline);
    for (unsigned j=0;j<2;++j) assert(parents[j].refs==1 && dirs[j].refs==1);
    for (unsigned j=0;j<3;++j) assert(!files[j].refs);
    if (collision==i+1) return EEXIST;
    if (rename_error==i+1) return EIO;
    *closed = close_error==i+1 ? EBADF : 0;
    mask|=1u<<i;
    return 0;
}
#else
enum {KAUTH_VNODE_SEARCH=1,KAUTH_VNODE_READ_DATA=2};
static int proc_pid(proc_t p){return p==11;}
static int VFS_ROOT(mount_t mp,vnode_t *out,int ctx){
    assert(mp==&volume && ctx==9);
    return bad_root?EIO:take(&root,out);
}
static int vnode_authorize(vnode_t v,vnode_t parent,int op,int ctx){
    assert(ctx==9 && !parent && v->refs);
    assert(op==(v->directory?KAUTH_VNODE_SEARCH:KAUTH_VNODE_READ_DATA));
    return deny && deny==v->attrs.va_fileid?EACCES:0;
}
// Only the prior widget stage supplies the live mount and verified LS names.
static int nx_widget_mount(vnode_t r,mount_t mp){
    assert(r==&root && root.refs && mp==&volume);
    return grow && !physical && !revoked && nx769j_hfs_shadow_active() &&
        !volume.ro && volume.flags==MNT_JOURNALED && !strcmp(volume.f_fstypename,"hfs")?0:EROFS;
}
static int nx_widget_cache(vnode_t r,mount_t mp,vnode_t *out){
    assert(r==&root && mp==&volume);
    return take(&cache,out);
}
static int nx_widget_expect(vnode_t v,const char *name,vnode_t target){
    assert(v==&cache && cache.refs && !target);
    for (unsigned i=0;i<2;++i)
        if (!strcmp(name,nx_widget_stores[i].name)) return (original_ls & (1u<<i))?EEXIST:0;
    abort();
}
static int nx_widget_identity(vnode_t v,mount_t mp,uint32_t id,uint32_t parent,
                              const struct nx_widget_store *s){
    assert(mp==&volume && parent==6732 && v->refs);
    for (unsigned i=0;i<2;++i)
        if (s==nx_widget_stores+i && v==stores+i && s->id==id)
            return wrong_ls==i+1?ESTALE:0;
    abort();
}
enum {LOOKUP=1,OP_OPEN=2,USEDVP=4,NOCROSSMOUNT=8,NAMEI_NOFOLLOW_ANY=16,NAMEI_RESOLVE_BENEATH=32};
enum {O_RDONLY=0,O_DIRECTORY=1,O_NOFOLLOW_ANY=2,O_CLOEXEC=4,AUTH_OPEN_NOAUTHFD=-1};
enum {RENAME_EXCL=1,RENAME_NOFOLLOW_ANY=2,RENAME_RESOLVE_BENEATH=4};
struct nameidata {vnode_t ni_dvp;unsigned ni_flag;};
struct renameatx_np_args {int fromfd,tofd;user_addr_t from,to;unsigned flags;};
#define CAST_USER_ADDR_T(x) ((uintptr_t)(x))
#define NDINIT(nd,lookup,op,flags,seg,path,ctx) do { \
    assert((lookup)==LOOKUP && (op)==OP_OPEN && (flags)==12 && (seg)==UIO_SYSSPACE); \
    assert(!strcmp((const char *)(path),".") && (ctx)==9); (nd)->ni_flag=0; \
} while(0)
static int copyout(const char *src,user_addr_t dest,size_t n){
    assert(dest==(uintptr_t)area+0xc00 || dest==(uintptr_t)area+0xd00);
    assert(n==strlen(src)+1 && n<80 && (!strcmp(src,KIND)||!strcmp(src,SAVED)));
    if (++copies==fail_copy) return EFAULT;
    memcpy((void *)dest,src,n);return 0;
}
static int open1(int ctx,struct nameidata *nd,int flags,struct vnode_attr *va,
                 void *a,void *b,int32_t *fd,int authfd){
    assert(ctx==9 && nd->ni_flag==48 && flags==7 && va && !a && !b && !opened && authfd==-1);
    assert(nd->ni_dvp==parents || nd->ni_dvp==parents+1);
    if (++open_count==fail_open) return EACCES;
    opened=nd->ni_dvp; *fd=19; return 0;
}
static int file_vnode(int fd,vnode_t *v){
    assert(fd==19 && opened && !bound_count);
    if (fail_hold==open_count) return EBADF;
    *v=fail_bind==open_count?&other:opened;
    ++bound_count;return 0;
}
static void file_drop(int fd){assert(fd==19 && bound_count--==1);}
static int close_nocancel(int p,int cred,int fd){
    assert(p==11 && cred==10 && fd==19 && !bound_count && opened);
    opened=NULL;return close_error==open_count?EBADF:0;
}
static int renameatx_np(int p,struct renameatx_np_args *r,int32_t *result){
    assert(p==11 && r->fromfd==19 && r->tofd==19 && r->flags==7 && result);
    assert(opened && opened->refs && bound_count==1 && grow && !physical && !revoked);
    const unsigned i=(unsigned)(opened-parents), bit=1u<<i;
    assert(i<2 && reads>=15 && bytes>=58472 && allocated);
    if (!strcmp((const char *)r->from,SAVED)) {
        assert(!strcmp((const char *)r->to,KIND) && (mask&bit));
        reverse_order=10*reverse_order+i+1;
        if (++reverse_count==rollback_error) return EIO;
        mask&=~bit;
        return 0;
    }
    assert(!strcmp((const char *)r->from,KIND) && !strcmp((const char *)r->to,SAVED));
    assert(saved_ls==3 && !original_ls && !wrong_ls && i==attempted++ && !(mask&bit));
    if (collision==i+1) return EEXIST;
    if (rename_error==i+1) return EIO;
    mask|=bit;
    if (drift_ls==i+1) saved_ls=0;
    if (offline==100+i) revoked=1;
    return late_failure==i+1?EIO:0;
}
#endif
"""

CASES = r"""
static void reset(void) {
    utc=1797926400;
    volume=(struct mount){"hfs",MNT_JOURNALED,false};
    acquired=released=probes=attempted=mask=reads=bytes=0;
    offline=missing=attr_error=occupied=rename_error=collision=close_error=0;
    bad_after=lost_after=short_at=io_at=corrupt_at=lookup_error=0;
    oom=false;
    other=(struct node){.mp=&volume,.directory=true};
    for (unsigned i=0;i<2;++i) {
        parents[i]=(struct node){.mp=&volume,.directory=true,
            .attrs={.va_fileid=parent_ids[i],.va_linkid=parent_ids[i],.supported=255}};
        dirs[i]=(struct node){.mp=&volume,.directory=true,
            .attrs={.va_fileid=dir_ids[i],.va_linkid=dir_ids[i],.va_parentid=parent_ids[i],
                    .va_uid=501,.va_gid=501,.va_nchildren=i+1,.supported=255}};
    }
    for (unsigned i=0;i<3;++i)
        files[i]=(struct node){.mp=&volume,
            .attrs={.va_fileid=file_ids[i],.va_linkid=file_ids[i],.va_parentid=dir_ids[i!=0],.va_uid=501,
                    .va_gid=501,.va_nlink=1,.va_data_size=sizes[i],.supported=255}};
#ifdef NX769J_WIDGET_REFRESH
    original_ls=wrong_ls=reverse_count=reverse_order=open_count=bound_count=0;
    fail_open=fail_bind=fail_hold=fail_copy=copies=late_failure=rollback_error=0;
    bad_root=deny=read_index=revoked=drift_ls=0;
    grow=true;physical=false;saved_ls=3;
    root=(struct node){.mp=&volume,.directory=true,.root=true};
    cache=(struct node){.mp=&volume,.directory=true};
#endif
}
#ifdef NX769J_WIDGET_REFRESH
static void check(int status,unsigned count,unsigned final_mask,unsigned forward,unsigned reverse){
    unsigned moved=99;
    int rc=nx_cal_refresh(11,(uintptr_t)area,&volume,&moved);
    if(rc!=status || moved!=count || mask!=final_mask || attempted!=forward || reverse_order!=reverse)
        fprintf(stderr,"case %u got rc=%d moved=%u mask=%u tries=%u undo=%u\n",
                tested,rc,moved,mask,attempted,reverse_order);
    assert(rc==status && moved==count && mask==final_mask);
    assert(attempted==forward && reverse_order==reverse);
    assert(!allocated && acquired==released && !other.refs && !opened && !bound_count);
    assert(!root.refs && !cache.refs && !stores[0].refs && !stores[1].refs);
    for(unsigned i=0;i<2;++i) assert(!parents[i].refs && !dirs[i].refs);
    for(unsigned i=0;i<3;++i) assert(!files[i].refs);
    ++tested;
}
#define DENY(err) check(err,0,0,0,0)
int main(void) {
    for(unsigned i=0;i<3;++i) assert(fread(pieces[i],1,sizes[i],stdin)==sizes[i]);
    assert(fgetc(stdin)==EOF && !ferror(stdin));
    reset(); check(0,2,3,2,0); assert(reads==30 && bytes==2*58472);
    unsigned moved=9;
    assert(nx_cal_refresh(10,(uintptr_t)area,&volume,&moved)==EINVAL && !moved);
    assert(nx_cal_refresh(11,UINT64_MAX,&volume,&moved)==EINVAL && !moved);
    assert(nx_cal_refresh(11,0,&volume,&moved)==EINVAL && !moved);
    assert(nx_cal_refresh(11,(uintptr_t)area,&volume,NULL)==EINVAL);
    assert(nx_cal_refresh(11,(uintptr_t)area,NULL,&moved)==EROFS && !moved);
    reset(); utc=1797926399; DENY(EAGAIN); assert(!probes && !acquired);
    reset(); utc=4102444800LL; DENY(EAGAIN);
    reset(); offline=1; DENY(EROFS);
    reset(); physical=true; DENY(EROFS);
    reset(); grow=false; DENY(EROFS);
    reset(); volume.flags=0; DENY(EROFS);
    reset(); volume.ro=true; DENY(EROFS);
    reset(); volume.f_fstypename="apfs"; DENY(EROFS);
    reset(); bad_root=1; DENY(EIO);
    reset(); oom=true; DENY(ENOMEM);
    for(unsigned i=1;i<=2;++i){
        reset(); saved_ls=3^i; DENY(ENOENT);
        reset(); original_ls=i; DENY(EEXIST);
        reset(); wrong_ls=i; DENY(ESTALE);
        reset(); occupied=i; DENY(EEXIST);
        reset(); deny=parent_ids[i-1]; DENY(EACCES);
        reset(); deny=dir_ids[i-1]; DENY(EACCES);
        reset(); parents[i-1].mp=&foreign; DENY(EXDEV);
        reset(); dirs[i-1].mp=&foreign; DENY(EXDEV);
        reset(); parents[i-1].attrs.va_linkid++; DENY(ESTALE);
        reset(); dirs[i-1].attrs.va_linkid++; DENY(ESTALE);
        reset(); dirs[i-1].attrs.va_nchildren++; DENY(ESTALE);
        reset(); lookup_error=i; DENY(EIO);
        reset(); collision=i; check(EEXIST,0,0,i,i-1);
        reset(); rename_error=i; check(EIO,0,0,i,i-1);
        reset(); late_failure=i; check(EIO,0,0,i,i==1?1:21);
        reset(); close_error=i; check(EBADF,0,0,i,i==1?1:21);
        reset(); fail_open=i; check(EACCES,0,0,i-1,i-1);
        reset(); fail_hold=i; check(EBADF,0,0,i-1,i-1);
        reset(); fail_bind=i; check(EXDEV,0,0,i-1,i-1);
        reset(); lost_after=i; check(ENOENT,i,i,i,i-1);
        reset(); bad_after=i; check(ESTALE,i,i,i,i-1);
        reset(); offline=99+i; check(EROFS,i,(1u<<i)-1,i,0);
        reset(); drift_ls=i; check(ENOENT,i,0,i,i==1?1:21);
        reset(); rollback_error=i; late_failure=2; check(EIO,2,i==1?2:1,2,21);
    }
    for(unsigned i=0;i<3;++i){
        reset(); deny=file_ids[i]; DENY(EACCES);
        reset(); files[i].mp=&foreign; DENY(EXDEV);
        reset(); files[i].attrs.va_linkid++; DENY(ESTALE);
        reset(); files[i].attrs.va_nlink++; DENY(ESTALE);
        reset(); files[i].attrs.va_parentid++; DENY(ESTALE);
    }
    for(unsigned i=1;i<=4;++i){
        reset(); fail_copy=i; check(EFAULT,0,0,(i-1)/2,(i-1)/2);
    }
    for(unsigned i=1;i<=15;++i){
        reset(); short_at=i; DENY(EIO);
        reset(); corrupt_at=i; DENY(EAUTH);
        reset(); short_at=i+15; check(EIO,0,0,2,21);
        reset(); corrupt_at=i+15; check(EAUTH,0,0,2,21);
        reset(); io_at=i+15; late_failure=2; check(EIO,2,0,2,21);
    }
    printf("PASS Combined Calendar cases=%u bytes=58472 moves=2\n",tested);
}
#else
static void expect(mount_t mp,int status,unsigned moves,unsigned tries) {
    unsigned moved=0;
    int actual=nx_cal_refresh(11,0x1234,mp,&moved);
    assert(actual==status && moved==moves && attempted==tries && mask==(1u<<moves)-1);
    assert(!allocated && acquired==released && !other.refs);
    for (unsigned i=0;i<2;++i) assert(!parents[i].refs && !dirs[i].refs);
    for (unsigned i=0;i<3;++i) assert(!files[i].refs);
    ++tested;
}
#define CHECK(code) expect(&volume,code,0,0)
int main(void) {
    for (unsigned i=0;i<3;++i) assert(fread(pieces[i],1,sizes[i],stdin)==sizes[i]);
    assert(fgetc(stdin)==EOF && !ferror(stdin));
    reset(); expect(&volume,0,2,2);
    reset(); utc=1797926399; CHECK(EAGAIN); assert(!probes && !acquired);
    reset(); utc=4102444800LL; CHECK(EAGAIN);
    reset(); utc=4102444799LL; expect(&volume,0,2,2);
    reset(); offline=1; CHECK(EROFS); assert(!acquired);
    reset(); offline=2; CHECK(EROFS); assert(reads==15);
    reset(); offline=3; expect(&volume,EROFS,1,1);
    reset(); expect(NULL,EROFS,0,0);
    reset(); volume.ro=true; CHECK(EROFS);
    reset(); volume.flags=0; CHECK(EROFS);
    reset(); volume.f_fstypename="apfs"; CHECK(EROFS);
    reset(); oom=true; CHECK(ENOMEM);
    for (unsigned i=0;i<2;++i) {
        reset(); missing=parent_ids[i]; CHECK(ENOENT);
        reset(); parents[i].mp=&foreign; CHECK(EXDEV);
        reset(); parents[i].directory=false; CHECK(EXDEV);
        reset(); parents[i].covered=true; CHECK(EXDEV);
        reset(); parents[i].root=true; CHECK(EXDEV);
        reset(); dirs[i].mp=&foreign; CHECK(EXDEV);
        reset(); dirs[i].directory=false; CHECK(EINVAL);
        reset(); dirs[i].covered=true; CHECK(EXDEV);
        reset(); attr_error=dir_ids[i]; CHECK(EIO);
        reset(); dirs[i].attrs.va_fileid+=(1ULL<<32); CHECK(ESTALE);
        reset(); dirs[i].attrs.va_parentid++; CHECK(ESTALE);
        reset(); dirs[i].attrs.va_uid++; CHECK(ESTALE);
        reset(); dirs[i].attrs.va_gid++; CHECK(ESTALE);
        reset(); dirs[i].attrs.va_nchildren++; CHECK(ESTALE);
        reset(); dirs[i].attrs.va_nchildren--; CHECK(ESTALE);
        reset(); dirs[i].attrs.supported &= ~A_va_nchildren; CHECK(ESTALE);
        reset(); lookup_error=i+1; CHECK(EIO);
        reset(); occupied=i+1; CHECK(EEXIST); assert(!reads);
        reset(); collision=i+1; expect(&volume,EEXIST,i,i+1);
        reset(); rename_error=i+1; expect(&volume,EIO,i,i+1);
        reset(); close_error=i+1; expect(&volume,EBADF,i+1,i+1);
        reset(); bad_after=i+1; expect(&volume,ESTALE,i+1,i+1);
        reset(); lost_after=i+1; expect(&volume,ENOENT,i+1,i+1);
    }
    for (unsigned i=0;i<3;++i) {
        reset(); missing=file_ids[i]; CHECK(ENOENT);
        reset(); attr_error=file_ids[i]; CHECK(EIO);
        reset(); files[i].mp=&foreign; CHECK(EXDEV);
        reset(); files[i].directory=true; CHECK(EXDEV);
        reset(); files[i].stream=true; CHECK(EXDEV);
        reset(); files[i].attrs.va_uid++; CHECK(ESTALE);
        reset(); files[i].attrs.va_gid++; CHECK(ESTALE);
        reset(); files[i].attrs.va_fileid+=(1ULL<<32); CHECK(ESTALE);
        reset(); files[i].attrs.va_parentid=dir_ids[i==0]; CHECK(ESTALE);
        reset(); files[i].attrs.va_nlink=2; CHECK(ESTALE);
        reset(); files[i].attrs.va_data_size++; CHECK(ESTALE);
        reset(); files[i].attrs.supported &= ~A_va_parentid; CHECK(ESTALE);
    }
    for (unsigned i=1;i<=15;++i) {
        reset(); short_at=i; CHECK(EIO); assert(reads==i);
        reset(); io_at=i; CHECK(EIO); assert(reads==i);
        reset(); corrupt_at=i; CHECK(EAUTH); assert(reads==((i+4)/5)*5);
    }
    printf("PASS Calendar cases=%u bytes=58472 moves=2\n",tested);
}
#endif
"""


class CalendarCache(unittest.TestCase):
    @unittest.skipUnless(CC, 'requires a C compiler')
    def test_build_guards(self):
        # The preprocessor checks do not depend on XNU types or SDK headers.
        for profile, extra in ((STANDALONE, ('NX769J_HFS_SHADOW_GROW', 'NX769J_WIDGET_LS_SHADOW',
                                            'NX769J_HFS_SHADOW_PACK', 'NX769J_WIDGET_REFRESH')),
                               (REFRESH, ('NX769J_CALENDAR_CACHE',))):
            for disabled in profile:
                for value in (None, 0, 2):
                    flags = [f'-D{k}=1' for k in profile if k != disabled]
                    if value is not None:
                        flags.append(f'-D{disabled}={value}')
                    self.reject(flags)
            for conflict in (*EXCLUDED, *extra):
                self.reject([f'-D{k}=1' for k in (*profile, conflict)])
        self.reject([*(f'-D{k}=1' for k in REFRESH), '-DNX769J_HFS_SHADOW_PACK=2'])

    def reject(self, flags):
        with self.subTest(flags=flags):
            result = subprocess.run([CC, '-E', '-x', 'c', *flags, INC],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'Calendar recovery requires', result.stderr)

    def exercise(self, folder, profile=STANDALONE):
        if not CC or os.name != 'posix' or not Path('/usr/include/openssl/sha.h').exists():
            self.skipTest('requires POSIX, a C compiler and OpenSSL headers')
        source, blobs = fixture(folder)
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'calendar'
            command = [CC, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                       '-Wno-deprecated-declarations', *shlex.split(os.getenv('CFLAGS', '')),
                       '-UNDEBUG', *(f'-D{k}=1' for k in profile),
                       '-x', 'c', '-', '-lcrypto', '-o', exe]
            subprocess.run(command, input=(VFS+source+CASES).encode(), check=True)
            proc = subprocess.run([exe], input=blobs, capture_output=True, timeout=12)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors='replace'))
            self.assertIn(b'bytes=58472 moves=2', proc.stdout)
            print('R295' if folder else 'Synthetic', proc.stdout.decode().strip())

    def test_mock_vfs(self):
        self.exercise(None)

    def test_widget_refresh(self):
        self.exercise(None, REFRESH)
        self.exercise(None, (*REFRESH, 'NX769J_HFS_SHADOW_PACK'))

    @unittest.skipUnless(os.getenv('NX769J_CALENDAR_ROLLBACK'), 'provide the R295 rollback directory')
    def test_original_r295_slices(self):
        self.exercise(Path(os.environ['NX769J_CALENDAR_ROLLBACK']))
        self.exercise(Path(os.environ['NX769J_CALENDAR_ROLLBACK']), REFRESH)


if __name__ == '__main__':
    unittest.main()
