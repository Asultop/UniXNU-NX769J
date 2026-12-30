"""Exercise the two-store widget experiment entirely in an in-memory VFS.

Set NX769J_WIDGET_LS_ROLLBACK to a saved R295 rollback to test the actual
file digests. Otherwise use plain byte patterns with test-only hashes.
Neither test mounts a volume or writes a store to the filesystem.
"""
import hashlib
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parent
STORAGE = SCRIPTS.parent / 'package/storage'
INC = STORAGE / 'Nx769jWidgetLsShadow.inc'
CC = os.getenv('CC') or shutil.which('cc') or shutil.which('clang')
REQUIRED = ('WIDGET_LS_SHADOW', 'D94_RUNTIME', 'RESIDENT_IO', 'HFS_PREBOOT',
            'HFS_SHADOW', 'HFS_BV4', 'APFS_APP_ALIAS', 'APP_DIRECTORY')
EXCLUSIVE = ('HFS_16G', 'HFS_SESSION_TRIAL', 'HFS_EXPLICIT_D', 'HFS_LS_ARCHIVE',
             'HFS_LS_REBUILD', 'HFS_PERSONA_ARCHIVE', 'LS_R281_SLOT',
             'HFS_BV4_PROBE', 'CALENDAR_CACHE', 'WIDGET_LS_PERSIST')
FLAGS = ['-DNX769J_' + name + '=1' for name in REQUIRED]
GROW = '-DNX769J_HFS_SHADOW_GROW=1'


def fixture(rollback):
    sys.path.insert(0, str(SCRIPTS))
    try:
        from nx769j_display_calendar_parent import STORES, pinned
    finally:
        sys.path.pop(0)
    src = INC.read_text(encoding='utf-8')
    blobs = []
    for spec in STORES[:2]:
        file_id, size, _, digest = spec
        if rollback:
            blobs.append(pinned(Path(rollback), spec))
        else:
            # Change only the two SHA-256 pins in the compiler input.
            blob = bytes([file_id % 251]) * size
            pattern = r',\s*'.join(f'0x{v:02x}' for v in bytes.fromhex(digest))
            test_pin = ','.join(f'0x{v:02x}' for v in hashlib.sha256(blob).digest())
            src, n = re.subn(pattern, test_pin, src)
            if n != 1:
                raise ValueError('Expected a single original store digest')
            blobs.append(blob)
    runtime = runpy.run_path(str(SCRIPTS / 'test_nx769j_runtime.py'))['additions']()
    pos = runtime.index('static int\nnx769j_ram_child(')
    child = runtime[pos:runtime.index('\n}', pos)+2]
    return '\n'.join((VFS, child, src, CASES)), b''.join(blobs)


VFS = r'''
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <errno.h>
#include <openssl/sha.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include "Nx769jUfsShutdown.h"

#ifndef EAUTH
#define EAUTH EACCES
#endif
#define MIN(a,b) ((a)<(b)?(a):(b))
#define NULLVP NULL
#define NODEV ((dev_t)-1)
#define MAIN "com.apple.LaunchServices-33554481-v2.csstore"
#define IS(x) (strcmp(scenario,(x))==0)
static const char *scenario;

typedef int proc_t, vfs_context_t;
typedef uintptr_t user_addr_t;
typedef char *caddr_t;
typedef int64_t daddr64_t;
enum { MNT_JOURNALED=1, MNT_NOATIME=2, KAUTH_VNODE_READ_DATA=3, KAUTH_VNODE_SEARCH=4 };
enum { VNODE_LOOKUP_NOFOLLOW_ANY=1, VNODE_LOOKUP_NOCROSSMOUNT=2, VNODE_READ=4 };
enum { UIO_READ=1, UIO_SYSSPACE=2, Z_WAITOK=4 };
struct vfsstatfs {const char *f_fstypename; unsigned f_bsize,f_blocks;};
struct mount {struct vfsstatfs fs; int flags,sector; bool ro;};
typedef struct mount *mount_t;
static struct mount m,foreign;
enum { DIR_NODE, FILE_NODE, DEV_NODE, SYMLINK_NODE };
struct node {
    mount_t mount;
    unsigned id,parent,kind,refs;
    bool root,covered,stream;
};
typedef struct node *vnode_t;
static struct node dirs[8],dev,files[2],alien,replacements[2];
static vnode_t slots[4];
static const char *const names[4]={MAIN,("SystemDataOnly-" MAIN),".nx769j-widget-main",".nx769j-widget-system"};
static const unsigned ids[8]={2,53,281,291,294,6728,6730,6732};
static const char *const parts[8]={NULL,"mobile","Containers","Data","InternalDaemon",NULL,"Library","Caches"};
static unsigned sizes[2]={11726848,11152876}, refs,held,opened,allocated,attempts,seq,reads[2];
static unsigned blocks[2]={367733,682626}, state, seen, copies;
static uint8_t *input[2];
static bool active,post_fault;
static int budget;
static uint8_t scratch[4096];
#define vnode_mount(v) ((v)->mount)
#define vnode_isvroot(v) ((v)->root)
#define vnode_mountedhere(v) ((v)->covered)
#define vnode_isreg(v) ((v)->kind==FILE_NODE)
#define vnode_isdir(v) ((v)->kind==DIR_NODE)
#define vnode_isnamedstream(v) ((v)->stream)
#define vnode_isblk(v) ((v)->kind==DEV_NODE)
#define vnode_specrdev(v) ((v)->id)
#define vfs_flags(mp) ((mp)->flags)
#define vfs_isrdonly(mp) ((mp)->ro)
#define vfs_statfs(mp) (&(mp)->fs)
#define vfs_devblocksize(mp) ((mp)->sector)
#define vfs_context_current() 11
#define vfs_context_ucred(ctx) ((ctx)+1)
#define vfs_context_proc(ctx) ((ctx)-10)
#define proc_pid(p) (IS("not-init")?2:(p))
uint32_t nx769j_ufs_shutdown_state(void){return state;}
int nx769j_hfs_shadow_active(void){return active;}
int32_t nx769j_hfs_shadow_budget(void){return budget;}
#ifdef NX769J_HFS_SHADOW_GROW
int nx769j_hfs_shadow_grow_ready(void){
    return active && budget>0 && !IS("grow-not-ready") &&
        !(IS("grow-revoked") && opened) && !(IS("grow-lost") && attempts);
}
uint64_t nx769j_owner_hfs_blocks(void){
    if(IS("no-media")) return 0;
    if(IS("wrong-media") || (IS("media-revoked") && opened) ||
       (IS("media-lost") && attempts)) return 786432;
    return 4194304;
}
#endif
dev_t nx769j_resident_device(unsigned minor){
    assert(minor==2);return IS("no-device")?NODEV:21;
}
static vnode_t take(vnode_t v){++v->refs;++refs;return v;}
static void vnode_put(vnode_t v){assert(v && v->refs && refs);--v->refs;--refs;}
static vnode_t vfs_devvp(mount_t mp){
    assert(mp==&m);return IS("missing-devvp")?NULL:take(&dev);
}
static int vnode_lookupat(const char *name,int flags,vnode_t *out,int ctx,vnode_t parent){
    assert(flags==3 && ctx==11 && parent->refs && !strchr(name,'/'));
    if(parent==dirs+7){
        if(IS("lookup-lost") && attempts>=2) return EIO;
        for(int i=0;i<4;i++) if(!strcmp(name,names[i])){
            if(!slots[i]) return ENOENT;
            if(slots[i]->kind==SYMLINK_NODE) return ELOOP;
            *out=take(slots[i]);return 0;
        }
        assert(0); // No lookups of either historical archive.
    }
    for(unsigned i=1;i<8;i++) if(parts[i] && !strcmp(name,parts[i])){
        assert(parent==dirs+i-1);
        *out=take(&dirs[i]);return 0;
    }
    assert(0);return ENOENT;
}
static int VFS_VGET(mount_t mp,unsigned id,vnode_t *out,int ctx){
    assert(id==6728 && mp==&m && ctx==11);
    if(IS("no-container")) return ENOENT;
    *out=take(dirs+5);return 0;
}
static int vnode_authorize(vnode_t v,vnode_t parent,int action,int ctx){
    assert(!parent && v->refs && ctx==11);
    assert(action==(vnode_isdir(v)?KAUTH_VNODE_SEARCH:KAUTH_VNODE_READ_DATA));
    if((IS("deny-search") && v==dirs+5) || (IS("deny-read") && v==files+1)) return EACCES;
    return 0;
}

struct vnode_attr {
    uint64_t va_fileid,va_linkid,va_parentid,va_uid,va_gid,va_mode,va_nlink,va_data_size,va_data_alloc;
    unsigned requested,supported;
};
enum {A_va_fileid=1,A_va_linkid=2,A_va_parentid=4,A_va_uid=8,A_va_gid=16,
      A_va_mode=32,A_va_nlink=64,A_va_data_size=128,A_va_data_alloc=256};
#define VATTR_INIT(a) memset(a,0,sizeof(*(a)))
#define VATTR_WANTED(a,k) ((a)->requested|=A_##k)
#define VATTR_IS_SUPPORTED(a,k) ((a)->supported & A_##k)
#define VATTR_IS(a,k,v) (VATTR_IS_SUPPORTED(a,k) && (a)->k==(v))
static int vnode_getattr(vnode_t v,struct vnode_attr *va,int ctx){
    assert(v->refs && ctx==11);
    va->supported=va->requested;
    va->va_uid=501;va->va_gid=501;va->va_fileid=va->va_linkid=v->id;va->va_parentid=v->parent;
    if(vnode_isreg(v)){
        int i=v==files+1;
        assert(v==files+i);
        va->va_mode=0100660;va->va_nlink=1;
        va->va_data_size=sizes[i];va->va_data_alloc=(sizes[i]+4095)&~4095u;
        if(i){
            if(IS("attribute-error")) return EIO;
            if(IS("unsupported")) va->supported&=~A_va_mode;
            if(IS("wrong-linkid")) ++va->va_linkid;
            if(IS("hardlink")) ++va->va_nlink;
            if(IS("wrong-owner")) ++va->va_uid;
            if(IS("wrong-group")) ++va->va_gid;
            if(IS("wrong-mode")) va->va_mode|=04000;
            if(IS("wrong-size")) --va->va_data_size;
            if(IS("wrong-allocation")) va->va_data_alloc+=4096;
        }
    }
    return 0;
}
static int VNOP_BLOCKMAP(vnode_t v,unsigned offset,size_t n,daddr64_t *block,size_t *run,
                         void *unused,int flags,int ctx){
    int i=v==files+1;
    assert(v==files+i && v->refs && ctx==11 && !unused && flags==VNODE_READ);
    assert(n==sizes[i]-offset && (!offset || (i && offset==1537*4096)));
    if(IS("mapping-error")) return EIO;
    *block=(offset?684925:blocks[i])*(4096/m.sector);
    *run=(!offset && i)?1537*4096:n;
    if(!i && IS("main-address")) ++*block;
    if(i && !offset && IS("system-address")) ++*block;
    if(offset && IS("last-address")) *block=-1;
    if(offset && IS("short-run")) --*run;
    return 0;
}
static int vn_rdwr(int rw,vnode_t v,char *buf,unsigned n,unsigned offset,int seg,int flags,
                   int cred,int *resid,int p){
    int i=v==files+1;
    assert(v==files+i && v->refs && p==1 && cred==12 && flags==0 && rw==UIO_READ && seg==UIO_SYSSPACE);
    assert(n && n<=16384 && offset+n<=sizes[i]);
    if(IS("read-denied") && i) return EACCES;
    memcpy(buf,input[i]+offset,n);
    if(IS("short-read") && i && offset+n==sizes[i]) *resid=1;
    if((!i && IS("bad-main")) || (i && IS("bad-system"))) buf[n-1]^=1;
    if(IS("verify-once") && attempts==2 && !post_fault){buf[0]^=1;post_fault=true;}
    if(IS("verify-rollback") && attempts>=2) buf[0]^=1;
    reads[i]+=n;
    return 0;
}
static void *kalloc_data(size_t n,int flags){
    assert(n==16384 && flags==Z_WAITOK && !allocated);
    if(IS("no-memory")) return NULL;
    ++allocated;return malloc(n);
}
static void kfree_data(void *ptr,size_t n){assert(n==16384 && allocated--==1);free(ptr);}

enum { LOOKUP=1,OP_OPEN=2,USEDVP=4,NOCROSSMOUNT=8,NAMEI_NOFOLLOW_ANY=16,NAMEI_RESOLVE_BENEATH=32 };
enum { O_RDONLY=0,O_DIRECTORY=1,O_NOFOLLOW_ANY=2,O_CLOEXEC=4,AUTH_OPEN_NOAUTHFD=-1 };
enum { RENAME_EXCL=1,RENAME_NOFOLLOW_ANY=2,RENAME_RESOLVE_BENEATH=4 };
struct nameidata {vnode_t ni_dvp;unsigned ni_flag;};
struct renameatx_np_args {int fromfd,tofd;user_addr_t from,to;unsigned flags;};
#define CAST_USER_ADDR_T(x) ((uintptr_t)(x))
#define NDINIT(nd,lookup,op,flags,seg,path,ctx) do { \
    assert((lookup)==LOOKUP && (op)==OP_OPEN && (flags)==12 && (seg)==UIO_SYSSPACE); \
    assert(!strcmp((const char *)(path),".") && (ctx)==11); \
    (nd)->ni_flag=0; \
} while(0)
static int copyout(const char *src,user_addr_t dest,size_t n){
    assert(dest==(uintptr_t)scratch+0xc00 || dest==(uintptr_t)scratch+0xd00);
    assert(n==strlen(src)+1 && n<80 && !strchr(src,'/'));
    if(++copies==3 && IS("copyout-second")) return EFAULT;
    memcpy((void *)dest,src,n);return 0;
}
static int open1(int ctx,struct nameidata *nd,int flags,struct vnode_attr *va,
                 void *a,void *b,int32_t *fd,int authfd){
    assert(ctx==11 && nd->ni_dvp==dirs+7 && nd->ni_flag==48 && flags==7);
    assert(va && !a && !b && !opened && authfd==-1);
    if(IS("open-denied")) return EACCES;
    if(IS("lost-before-rename")) active=false;
    if(IS("moved-parent")) dirs[5].parent=200;
    *fd=17;++opened;return 0;
}
static int file_vnode(int fd,vnode_t *bound){
    assert(fd==17 && opened==1 && !held);
    if(IS("bad-fd")) return EBADF;
    *bound=IS("wrong-fd")?dirs+6:dirs+7;
    ++held;return 0;
}
static void file_drop(int fd){assert(fd==17 && held--==1);}
static int close_nocancel(int p,int cred,int fd){
    assert(p==1 && cred==12 && fd==17 && !held && opened--==1);
    return ((IS("close-first") && attempts==1) || (IS("close-second") && attempts==2)
        || (IS("close-rollback") && attempts==3))?EIO:0;
}
static int index_of(user_addr_t s){
    for(int i=0;i<4;i++) if(!strcmp((const char *)s,names[i]))return i;
    assert(0);return -1;
}
static int renameatx_np(int p,struct renameatx_np_args *req,int32_t *result){
    assert(active && opened==1 && held==1 && p==1 && result);
    assert(req->fromfd==17 && req->tofd==17 && req->flags==7);
    int from=index_of(req->from),to=index_of(req->to);
    assert(to==(from^2) && slots[from]==files+(from%2) && !slots[to]);
    assert(reads[0]>=sizes[0] && reads[1]>=sizes[1]);
    assert(state & NX_UFS_SHADOW);
    assert(!(state & NX_UFS_PHYSICAL));
#ifdef NX769J_HFS_SHADOW_GROW
    assert(m.fs.f_blocks==4194304 && nx769j_hfs_shadow_grow_ready() &&
           nx769j_owner_hfs_blocks()==4194304);
#else
    assert(m.fs.f_blocks==786432);
#endif
    seq=seq*10+from+1;
    ++attempts;
    if(!from && IS("rename-first")) return EACCES;
    if(from==1 && (IS("rename-second") || IS("rollback-denied") ||
                   IS("close-rollback") || IS("verify-rollback"))) return EACCES;
    if(from==2 && IS("rollback-denied")) return EACCES;
    slots[to]=slots[from];slots[from]=NULL;
    if(!from && IS("shadow-lost")) active=false;
    if(!from && IS("occupied-during-rollback")) slots[0]=&alien;
    if(!from && IS("first-late-error")) return EIO;
    if(from==1 && (IS("second-late-error") || IS("lookup-lost"))) return EIO;
    return 0;
}
'''

CASES = r'''
static void prepare(void){
    m=(struct mount){{"hfs",4096,786432},3,4096,false};
#ifdef NX769J_HFS_SHADOW_GROW
    m.fs.f_blocks=4194304;
#endif
    for(unsigned i=0;i<8;i++) dirs[i]=(struct node){
        .mount=&m,.id=ids[i],.parent=i?ids[i-1]:1,.kind=DIR_NODE,.root=!i,.refs=!i};
    dev=(struct node){.mount=&m,.id=21,.kind=DEV_NODE};
    for(int i=0;i<2;i++){
        files[i]=(struct node){.mount=&m,.id=i?43754:53739,.parent=6732,.kind=FILE_NODE};
        replacements[i]=(struct node){.mount=&m,.id=80001u+i,.parent=6732,.kind=FILE_NODE};
        slots[i]=files+i;slots[i+2]=NULL;reads[i]=0;
    }
    alien=(struct node){.mount=&m,.id=999,.parent=6732,.kind=FILE_NODE};
    active=true;post_fault=false;budget=254715;
    attempts=seq=copies=refs=held=opened=allocated=0;
    state=NX_UFS_ADMITTED|NX_UFS_HFSX|NX_UFS_SHADOW|NX_UFS_WRITE_SEEN;
}
static void trial(const char *label,unsigned want_seq,unsigned want_moved,bool ok){
    scenario=label;
    prepare();
    if(IS("sector-512")) { m.sector=512;state|=NX_UFS_SYNC_OK; }
    if(IS("read-only")) m.ro=true;
    if(IS("missing-journal")) m.flags&=~MNT_JOURNALED;
    if(IS("atime")) m.flags&=~MNT_NOATIME;
    if(IS("bad-fs")) m.fs.f_fstypename="apfs";
    if(IS("wrong-sector")) m.sector=1024;
    if(IS("bad-bsize")) m.fs.f_bsize=512;
    if(IS("wrong-geometry")) m.fs.f_blocks=m.fs.f_blocks==786432?4194304:786432;
    if(IS("short-volume")) --m.fs.f_blocks;
    if(IS("long-volume")) ++m.fs.f_blocks;
    if(IS("wrong-device")) dev.id=22;
    if(IS("not-block")) dev.kind=DIR_NODE;
    if(IS("not-root")) dirs[0].root=false;
    if(IS("covered-root")) dirs[0].covered=true;
    if(IS("foreign-root")) dirs[0].mount=&foreign;
    if(IS("physical")) state=NX_UFS_ADMITTED|NX_UFS_HFSX|NX_UFS_PHYSICAL;
    if(IS("mixed")) state|=NX_UFS_PHYSICAL;
    if(IS("inactive")) active=false;
    if(IS("unadmitted")) state&=~NX_UFS_ADMITTED;
    if(IS("not-hfsx")) state&=~NX_UFS_HFSX;
    if(IS("poisoned")) state|=NX_UFS_HW_ERROR;
    if(IS("stopped")) state|=NX_UFS_DRAIN_DONE;
    if(IS("transfer-fault")) state|=NX_UFS_TRANSFER_ERROR;
    if(IS("sync-fault")) state|=NX_UFS_SYNC_ERROR;
    if(IS("session-fault")) state|=NX_UFS_SESSION_ERROR;
    if(IS("frozen")) budget=-1;
    if(IS("full")) budget=0;
    if(IS("bad-directory")) ++dirs[3].id;
    if(IS("covered-dir")) dirs[5].covered=true;
    if(IS("foreign-dir")) dirs[6].mount=&foreign;
    if(IS("container-parent")) dirs[5].parent=292;
    if(IS("main-id")) ++files[0].id;
    if(IS("system-id")) ++files[1].id;
    if(IS("file-parent")) ++files[1].parent;
    if(IS("symlink")) files[0].kind=SYMLINK_NODE;
    if(IS("stream")) files[1].stream=true;
    if(IS("foreign-file")) files[1].mount=&foreign;
    if(IS("main-missing")) slots[0]=NULL;
    if(IS("system-missing")) slots[1]=NULL;
    if(IS("main-occupied")) slots[2]=&alien;
    if(IS("system-occupied")) slots[3]=&alien;
    if(IS("new-pair")) { files[0].id=80001; files[1].id=80002; }
    if(IS("archived-pair") || IS("new-after-archive")){
        slots[2]=files; slots[3]=files+1;
        slots[0]=IS("new-after-archive")?replacements:NULL;
        slots[1]=IS("new-after-archive")?replacements+1:NULL;
    }
    vnode_t before[4];memcpy(before,slots,sizeof(slots));
    unsigned moved=99;
    int error=nx769j_widget_ls_shadow(IS("wrong-proc")?2:1,IS("overflow")?UINT64_MAX:(uintptr_t)scratch,
                                      dirs,&m,&moved);
    if((!error)!=ok || moved!=want_moved || seq!=want_seq)
        fprintf(stderr,"case %s error=%d moved=%u seq=%u\n",label,error,moved,seq);
    assert((!error)==ok && moved==want_moved && seq==want_seq);
    if(!moved) assert(!memcmp(before,slots,sizeof(slots)));
    if(IS("new-pair") || IS("archived-pair") || IS("new-after-archive"))
        assert(error && !attempts && !reads[0] && !reads[1]);
    if(IS("new-pair")) assert(error==ESTALE);
    if(IS("archived-pair")) assert(error==ENOENT);
    if(IS("new-after-archive")) assert(error==EEXIST);
    if(ok){
        assert(!slots[0] && !slots[1] && slots[2]==files && slots[3]==files+1);
        assert(reads[0]==sizes[0]*2 && reads[1]==sizes[1]*2);
        // A second visit to this same overlay must leave both archives in
        // place, including after the service creates new main and system files.
        unsigned again=99;
        assert(nx769j_widget_ls_shadow(1,(uintptr_t)scratch,dirs,&m,&again)==ENOENT && !again);
        slots[0]=replacements; slots[1]=replacements+1;
        assert(nx769j_widget_ls_shadow(1,(uintptr_t)scratch,dirs,&m,&again)==EEXIST && !again);
        assert(slots[0]==replacements && slots[1]==replacements+1 && slots[2]==files && slots[3]==files+1);
        assert(reads[0]==sizes[0]*2 && reads[1]==sizes[1]*2 && attempts==2);
    }
    if(IS("occupied-during-rollback")) assert(slots[0]==&alien && slots[2]==files);
    if(IS("rollback-denied") || IS("shadow-lost") || IS("grow-lost") || IS("media-lost"))
        assert(!slots[0] && slots[2]==files);
    assert(!refs && !held && !opened && !allocated && dirs[0].refs==1);
    ++seen;
}
int main(void){
    for(int i=0;i<2;i++){
        input[i]=malloc(sizes[i]);
        assert(input[i] && fread(input[i],1,sizes[i],stdin)==sizes[i]);
    }
    assert(fgetc(stdin)==EOF && !ferror(stdin));
    const char *const reject[]={
        "wrong-proc","not-init","overflow","read-only","missing-journal","atime","bad-fs",
        "wrong-sector","bad-bsize","wrong-geometry","short-volume","long-volume",
        "wrong-device","not-block","missing-devvp","no-device",
        "not-root","covered-root","foreign-root","physical","mixed","inactive","unadmitted","not-hfsx",
        "poisoned","stopped","transfer-fault","sync-fault","session-fault","frozen","full",
        "bad-directory","covered-dir","foreign-dir","no-container","container-parent","deny-search",
        "main-id","system-id","file-parent","symlink","stream","foreign-file","main-missing",
        "system-missing","main-occupied","system-occupied","deny-read","attribute-error","unsupported",
        "wrong-linkid","hardlink","wrong-owner","wrong-group","wrong-mode","wrong-size","wrong-allocation",
        "main-address","system-address","last-address","short-run","mapping-error","read-denied",
        "short-read","bad-main","bad-system","no-memory","open-denied","bad-fd","wrong-fd",
        "lost-before-rename","moved-parent","new-pair","archived-pair","new-after-archive"
#ifdef NX769J_HFS_SHADOW_GROW
        ,"grow-not-ready","wrong-media","no-media","media-revoked","grow-revoked"
#endif
    };
    for(unsigned i=0;i<sizeof(reject)/sizeof(*reject);i++) trial(reject[i],0,0,false);
    trial("rename-first",1,0,false);
    trial("rename-second",123,0,false);
    trial("copyout-second",13,0,false);
    trial("close-first",13,0,false);
    trial("close-second",1243,0,false);
    trial("first-late-error",13,0,false);
    trial("second-late-error",1243,0,false);
    trial("verify-once",1243,0,false);
    trial("verify-rollback",123,2,false);
    trial("rollback-denied",123,2,false);
    trial("close-rollback",123,2,false);
    trial("occupied-during-rollback",1,1,false);
    trial("lookup-lost",12,2,false);
    trial("shadow-lost",1,1,false);
#ifdef NX769J_HFS_SHADOW_GROW
    trial("grow-lost",1,1,false);
    trial("media-lost",1,1,false);
#endif
    trial("sector-512",12,2,true);
    trial("sector-4096",12,2,true);
    free(input[0]);free(input[1]);
    printf("PASS %u cases including 8 verified rollbacks\n",seen);
}
'''


@unittest.skipUnless(CC, 'requires a C compiler and OpenSSL')
class WidgetLsShadow(unittest.TestCase):
    def test_build_guards(self):
        def check(flags):
            result = subprocess.run([CC, '-E', '-x', 'c', *flags, str(INC)],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('dedicated original HFSX shadow build', result.stderr)
        for flags in (FLAGS, FLAGS + [GROW]):
            for flag in FLAGS:
                with self.subTest(missing=flag, grow=GROW in flags):
                    other = [x for x in flags if x != flag]
                    check(other)
                    check(other + [flag[:-1] + '0'])
            for conflict in EXCLUSIVE:
                with self.subTest(conflict=conflict, grow=GROW in flags):
                    check(flags + ['-DNX769J_' + conflict + '=1'])
            check(flags + ['-DNX_HFS_HOST_GEOMETRY=1'])
        for bad in (0, 2):
            check(FLAGS + [f'-DNX769J_HFS_SHADOW_GROW={bad}'])

    def simulate(self, rollback):
        source, data = fixture(rollback)
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'widget-test'
            for grow in (False, True):
                with self.subTest(grow=grow):
                    flags = FLAGS + ([GROW] if grow else [])
                    subprocess.run([CC, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O2',
                                    '-Wno-deprecated-declarations', *shlex.split(os.getenv('CFLAGS', '')),
                                    '-UNDEBUG', '-I', str(STORAGE), *flags, '-x', 'c', '-', '-lcrypto',
                                    '-o', str(exe)], input=source, text=True, check=True)
                    output = subprocess.check_output([exe], input=data, timeout=90).decode()
                    self.assertEqual(output.count('NX769J WIDGET LS rollback error='), 8 if grow else 6)
                    self.assertIn(f'PASS {98 if grow else 91} cases', output)
                    print('grown' if grow else 'original', output.splitlines()[-1])

    def test_simulated(self):
        self.simulate(None)

    @unittest.skipUnless(os.getenv('NX769J_WIDGET_LS_ROLLBACK'), 'requires R295 rollback')
    def test_r295(self):
        self.simulate(os.environ['NX769J_WIDGET_LS_ROLLBACK'])


if __name__ == '__main__':
    unittest.main()
