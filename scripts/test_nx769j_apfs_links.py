"""Exercise the resident read-only APFS link parser and shared vnode paths."""
import io
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT / 'scripts/build-nx769j-resident-apfs.py'))
REPO = Path(os.getenv('NX769J_REFERENCE', ROOT / '3rds/nx789j-hakios-ios26'))
CC = os.getenv('CC') or shutil.which('gcc') or shutil.which('clang')


def section(source, start, end):
    i = source.index(start)
    return source[i:source.index(end, i)] + '\n'


# These synthetic entries include two links in one directory, a link
# in another directory, and a single-link file. Retain full 60-bit IDs.
MOCK = r"""
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#define APFS_ROOT_DIR_INO_NUM 2
#define APFS_OBJ_ID_MASK UINT64_C(0x0fffffffffffffff)
#define APFS_SYNTH_BASE (APFS_OBJ_ID_MASK-4095)
#define APFS_INCOMPAT_CASE_INSENSITIVE 1
#define APFS_TYPE_SIBLING_MAP 12
#define APFS_TYPE_SIBLING_LINK 5
#define APFS_DREC_EXT_TYPE_SIBLING_ID 1
#define APFS_DT_REG 8
#define APFS_DT_DIR 4
#define APFS_S_IFMT 0170000
#define APFS_S_IFREG 0100000
#define APFS_S_IFDIR 0040000
#define APFS_S_IFLNK 0120000
#define APFS_S_IFCHR 0020000
#define APFS_S_IFBLK 0060000
#define APFS_S_IFIFO 0010000
#define APFS_S_IFSOCK 0140000
#define FILE_ID UINT64_C(0x0ffffffe00000071)
static uint64_t LINK_BASE = FILE_ID+0x100;
#define MAKEENTRY 1
#define VNFS_NOCACHE 1
#define NULLVP NULL
#define __unused
#define APFS_HASH_BUCKETS 8
#define MAXPATHLEN 1024
#define APFS_MP(mp) (mp)
#define APFS_VP(v) ((v)->an)
#define APFS_VP_MOUNT(v) (APFS_VP(v)->an_mount)
#define apfs_vnodeop_p 0
#define os_atomic_inc(p,o) __atomic_fetch_add((p),1,__ATOMIC_RELAXED)
#define vnode_settag(v,t) ((void)0)
#define vnode_setmultipath(v) ((v)->multi=true)
#define vnode_vid(v) ((v)->vid)
#define thread_tid(t) (t)
#define bzero(p,n) memset(p,0,n)
#define kalloc_type(t,f) calloc(1,sizeof(t))
#define kfree_type(t,p) free(p)
#define cache_enter(dvp,vp,cnp) assert(!locked && (vp)->multi)
#define vnode_create(f,s,p,v) host_create(p,v)
#define strlcpy(p,q,n) strcpy(p,q)
#define VATTR_RETURN(v,a,x) ((v)->a=(x))
#define VATTR_SET_SUPPORTED(v,a) ((v)->has_name=true)
#define VATTR_IS_ACTIVE(v,a) ((v)->want_name)
enum vtype {VDIR,VREG,VLNK,VCHR,VBLK,VFIFO,VSOCK};
typedef struct vnode *vnode_t;
typedef struct apfs_mount *mount_t;
typedef int vfs_context_t;
typedef uint64_t ino64_t;
struct componentname {int cn_flags;char *cn_nameptr;int cn_namelen;};
struct vnode_attr {uint64_t va_linkid,va_fileid,va_parentid;char *va_name;bool want_name,has_name;};
struct apfs_inode {uint64_t obj_id,parent_id,size;int mode,nchildren,rdev;};
struct apfs_vol {int tree,incompat;};
struct apfs_synth {uint64_t id,parent;bool alias;};
struct apfs_mount {struct apfs_vol am_vol;unsigned am_node_found,am_node_named,am_node_made;
    struct apfs_node *am_hash[8]; struct apfs_synth am_synth[1];unsigned am_nsynth;
    uint64_t am_root_id; mount_t am_mp;};
struct apfs_node {struct apfs_node *an_next;struct apfs_mount *an_mount; vnode_t an_vp;
    struct apfs_origins *an_origins;struct apfs_inode an_ino; uint64_t an_id,an_parent,an_size;
    int an_mode; bool an_attached;};
struct vnode {struct apfs_node *an;unsigned vid,refs;bool multi,recycled;};
struct vnode_fsparam {mount_t vnfs_mp;int vnfs_vtype,vnfs_vops,vnfs_markroot,vnfs_marksystem,
    vnfs_rdev,vnfs_flags;uint64_t vnfs_filesize;char *vnfs_str;vnode_t vnfs_dvp;
    struct componentname *vnfs_cnp;struct apfs_node *vnfs_fsnode;};
static struct apfs_mount mount_data;
static _Thread_local uint64_t tid;
static _Thread_local int locked;
static pthread_mutex_t mutex=PTHREAD_MUTEX_INITIALIZER;
static uint64_t current_thread(void){return tid;}
static void apfs_lock(mount_t m){assert(m && !locked);assert(!pthread_mutex_lock(&mutex));locked=1;}
static void apfs_unlock(mount_t m){assert(m && locked);locked=0;assert(!pthread_mutex_unlock(&mutex));}
#define apfs_lock_inner apfs_lock
#define apfs_unlock_inner apfs_unlock
static unsigned allocations,discards;
static int reclaim_now,stale;
static unsigned failed_gets,collision;
static pthread_mutex_t rendezvous=PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t cv=PTHREAD_COND_INITIALIZER;
static void meet(unsigned *arrivals,unsigned count){
    assert(!locked && !pthread_mutex_lock(&rendezvous));
    ++*arrivals;
    assert(!pthread_cond_broadcast(&cv));
    while(*arrivals<count)assert(!pthread_cond_wait(&cv,&rendezvous));
    assert(!pthread_mutex_unlock(&rendezvous));
}
static int host_create(struct vnode_fsparam *p,vnode_t *vp){
    assert(!locked);
    if(p->vnfs_fsnode->an_origins) assert(p->vnfs_flags & VNFS_NOCACHE);
    *vp=calloc(1,sizeof(**vp));(*vp)->an=p->vnfs_fsnode;(*vp)->vid=42;(*vp)->refs=1;
    __atomic_fetch_add(&allocations,1,__ATOMIC_RELAXED);
    if(tid>=100 && tid<103)meet(&collision,3);
    return 0;
}
static void vnode_recycle(vnode_t vp){assert(!locked && !vp->an->an_attached);vp->recycled=true;}
static int vnode_getwithvid(vnode_t vp,unsigned vid){
    assert(!locked && vid==vp->vid);
    if(stale){++failed_gets;return ENOENT;}
    if(reclaim_now){
        reclaim_now=0;
        assert(!vp->refs);
        struct apfs_node *an=vp->an;
        apfs_lock(an->an_mount);
        unsigned b=(unsigned)(an->an_id^(an->an_id>>17))%APFS_HASH_BUCKETS;
        assert(an->an_mount->am_hash[b]==an);
        an->an_mount->am_hash[b]=an->an_next;
        apfs_unlock(an->an_mount);
        // Poison the old vnode before the caller sees the failed VID.
        free(an->an_origins);free(an);free(vp);
        ++failed_gets;
        return ENOENT;
    }
    __atomic_fetch_add(&vp->refs,1,__ATOMIC_RELAXED);return 0;
}
static void vnode_put(vnode_t vp){
    assert(!locked && __atomic_fetch_sub(&vp->refs,1,__ATOMIC_RELAXED)>0);
    if(vp->recycled){
        assert(!vp->refs);
        free(vp->an->an_origins);free(vp->an);free(vp);
        __atomic_fetch_add(&discards,1,__ATOMIC_RELAXED);
    }
}
static uint16_t le16(const void *p){uint16_t n;memcpy(&n,p,2);return n;}
static uint64_t le64(const void *p){uint64_t n;memcpy(&n,p,8);return n;}
static bool names_equal(const char *a,size_t n,const char *b,size_t m,bool fold){
    assert(!fold);return n==m && !memcmp(a,b,n);
}
static const char *names[]={"first","second","alias"};
static uint64_t parents[]={33,44,33};
static uint64_t canonical_parent=33;
struct apfs_cursor {uint64_t id;unsigned type,next;};
struct apfs_rec {uint64_t obj_id;unsigned type,key_len,val_len;uint8_t *key,*val;};
enum {OK, SHORT_KEY, BAD_MAP, BAD_LEN, SLASH, TRUNCATED, WRONG_DREC, MISSING, BAD_TYPE, IOERR};
static int fault;
static int apfs_seek(int *tree,uint64_t id,unsigned type,struct apfs_cursor *c){
    (void)tree; *c=(struct apfs_cursor){id,type,0};return fault==IOERR?EIO:0;
}
static int apfs_cursor_next(struct apfs_cursor *c,struct apfs_rec *r){
    static _Thread_local uint8_t key[16],val[300];
    memset(key,0,sizeof(key));memset(val,0,sizeof(val));
    *r=(struct apfs_rec){c->id,c->type,8,8,key,val};
    if(fault==MISSING)return ENOENT;
    if(c->type==12){
        if(c->id<LINK_BASE || c->id>LINK_BASE+2)return ENOENT;
        uint64_t id=FILE_ID+(fault==BAD_MAP);memcpy(val,&id,8);return 0;
    }
    if(c->id!=FILE_ID || c->next>=3)return ENOENT;
    unsigned i=c->next++;uint64_t id=LINK_BASE+i;uint16_t len=(uint16_t)strlen(names[i])+1;
    memcpy(key+8,&id,8);memcpy(val,&parents[i],8);memcpy(val+8,&len,2);memcpy(val+10,names[i],len);
    r->key_len=fault==SHORT_KEY?15:16;r->val_len=10+len;
    if(fault==BAD_LEN)val[9]=1;
    if(fault==SLASH)val[10]='/';
    if(fault==TRUNCATED)r->val_len=10;
    return 0;
}
static int apfs_lookup_internal(struct apfs_vol *vol,uint64_t parent,const char *name,
        size_t len,uint64_t *file,uint8_t *kind,uint64_t *link){
    (void)vol;
    for(unsigned i=0;i<3;i++){
        if(parent!=parents[i] || !names_equal(name,len,names[i],strlen(names[i]),false))continue;
        *file=FILE_ID;*kind=fault==BAD_TYPE?4:8;*link=LINK_BASE+i+(fault==WRONG_DREC);return 0;
    }
    return ENOENT;
}
static int apfs_lookup(struct apfs_vol *vol,uint64_t parent,const char *name,
        size_t len,uint64_t *file,uint8_t *kind){
    uint64_t link;return apfs_lookup_internal(vol,parent,name,len,file,kind,&link);
}
static int apfs_inode_get_named(struct apfs_vol *vol,uint64_t id,struct apfs_inode *ino,char *name,size_t len){
    (void)vol;(void)name;(void)len;
    if(id!=2 && (id<FILE_ID || id>FILE_ID+2))return ENOENT;
    int mode=id==2?APFS_S_IFDIR:id==FILE_ID+2?APFS_S_IFLNK:APFS_S_IFREG;
    *ino=(struct apfs_inode){id,canonical_parent,4096,mode,id==FILE_ID?3:1,0};return 0;
}
static int apfs_inode_size(struct apfs_vol *vol,const struct apfs_inode *ino,uint64_t *n){
    (void)vol;*n=ino->size;return 0;
}
"""

CASES = r"""
static struct vnode parents_vp[2];
static struct apfs_node parent_nodes[2];
static vnode_t observe(unsigned i){
    struct componentname c={MAKEENTRY,(char*)names[i],(int)strlen(names[i])};
    vnode_t vp=NULL;vnode_t parent=&parents_vp[i==1];
    assert(!apfs_node_vnode(&mount_data,FILE_ID,parent,&c,&vp));
    assert(vp && vp->multi && vp->an->an_id==FILE_ID);
    return vp;
}
static void validate(vnode_t vp,unsigned i){
    char buffer[MAXPATHLEN]={0};
    struct vnode_attr attr={.va_name=buffer,.want_name=true};
    attributes(vp->an,&attr);
    assert(attr.va_fileid==FILE_ID && attr.va_parentid==parents[i] && attr.va_linkid==LINK_BASE+i);
    assert(attr.has_name && !strcmp(buffer,names[i]));
}
static void *viewer(void *arg){
    unsigned i=(unsigned)(uintptr_t)arg;
    tid=100+i;
    vnode_t first=NULL;
    for(unsigned k=0;k<1000;k++){
        vnode_t vp=observe(i);
        if(!k)first=vp;
        assert(first==vp);
        validate(vp,i);
        vnode_put(vp);
    }
    return first;
}
static unsigned waiting,fell_back;
static void *overflow_viewer(void *arg){
    unsigned id=(unsigned)(uintptr_t)arg,route=1+id%2;
    tid=200+id;
    vnode_t vp=observe(route);
    meet(&waiting,8);
    struct apfs_origin current;
    apfs_current_origin(vp->an,&current);
    if(current.link==LINK_BASE){
        validate(vp,0);
        __atomic_fetch_add(&fell_back,1,__ATOMIC_RELAXED);
    } else {
        validate(vp,route);
    }
    vnode_put(vp);
    return vp;
}
static void release_all(void){
    for(unsigned i=0;i<8;i++)while(mount_data.am_hash[i]){
        struct apfs_node *node=mount_data.am_hash[i];
        assert(!node->an_vp->refs);
        mount_data.am_hash[i]=node->an_next;
        free(node->an_vp);free(node->an_origins);free(node);
    }
}
int main(void){
    struct apfs_origin o={0};
    uint8_t payload[28]={1,0,8,0,1,2,8,0,33};
    uint64_t link=0;
    assert(!apfs_drec_link(payload,16,&link) && link==33);
    for(size_t n=0;n<16;n++)assert(apfs_drec_link(payload,n,&link)==EIO);
    payload[6]=7;assert(apfs_drec_link(payload,16,&link)==EIO);payload[6]=8;
    payload[8]=0;assert(apfs_drec_link(payload,16,&link)==EIO);payload[8]=33;
    payload[0]=2;payload[2]=16;memcpy(payload+8,payload+4,4);payload[12]=33;payload[20]=37;
    assert(apfs_drec_link(payload,28,&link)==EIO);
    payload[4]=9;assert(!apfs_drec_link(payload,28,&link) && link==37);
    for(fault=SHORT_KEY;fault<=IOERR;fault++)
        assert(apfs_link_origin(&mount_data.am_vol,FILE_ID,0,33,NULL,0,&o)!=0);
    fault=OK;
    assert(apfs_link_file(&mount_data.am_vol,2,&link)==ENOENT);
    assert(apfs_link_file(&mount_data.am_vol,UINT64_MAX,&link)==ENOENT);
    assert(apfs_link_origin(&mount_data.am_vol,FILE_ID,LINK_BASE+2,44,NULL,0,&o)==ENOENT);
    mount_data.am_mp=&mount_data;
    for(unsigned i=0;i<2;i++){parents_vp[i].an=&parent_nodes[i];parent_nodes[i].an_id=parents[i];}
    tid=1;
    vnode_t vp=NULL,shared=NULL;
    // A mutually consistent forged record still cannot claim the reserved namespace.
    uint64_t original=LINK_BASE;
    LINK_BASE=APFS_SYNTH_BASE;
    assert(apfs_vget(&mount_data,FILE_ID,&vp,0)==EIO && !vp);
    LINK_BASE=original;
    canonical_parent=parents[0]=APFS_SYNTH_BASE+5;
    assert(apfs_vget(&mount_data,FILE_ID,&vp,0)==EIO && !vp);
    canonical_parent=parents[0]=33;
    assert(!apfs_vget(&mount_data,LINK_BASE+1,&shared,0));
    validate(shared,1);
    parents[1]=APFS_SYNTH_BASE;
    assert(apfs_vget(&mount_data,LINK_BASE+1,&vp,0)==EIO && !vp);
    parents[1]=44;
    LINK_BASE=APFS_SYNTH_BASE-1;
    struct componentname bad={MAKEENTRY,(char*)names[1],6};
    assert(apfs_node_vnode(&mount_data,FILE_ID,&parents_vp[1],&bad,&vp)==EIO && !vp);
    LINK_BASE=original;
    validate(shared,1);
    unsigned order[]={0,1,0,2,1,2,0};
    for(unsigned k=0;k<sizeof(order)/sizeof(*order);k++){
        unsigned i=order[k];vp=observe(i);
        assert(vp==shared);validate(vp,i);vnode_put(vp);
        assert(!apfs_vget(&mount_data,LINK_BASE+i,&vp,0) && vp==shared);
        validate(vp,i);vnode_put(vp);
    }
    assert(!apfs_vget(&mount_data,FILE_ID,&vp,0) && vp==shared);validate(vp,0);
    vnode_put(vp);vnode_put(shared);
    assert(!apfs_vget(&mount_data,FILE_ID+1,&vp,0) && !vp->multi);
    struct vnode_attr a={0};attributes(vp->an,&a);
    assert(a.va_linkid==FILE_ID+1 && a.va_parentid==33 && !a.has_name);
    vnode_put(vp);release_all();
    pthread_t workers[3];void *result[3];
    for(unsigned i=0;i<3;i++)assert(!pthread_create(&workers[i],NULL,viewer,(void*)(uintptr_t)i));
    for(unsigned i=0;i<3;i++)assert(!pthread_join(workers[i],&result[i]));
    assert(result[0]==result[1] && result[1]==result[2]);
    assert(allocations-discards==3 && discards==2);
    tid=1000;validate(result[0],0);
    pthread_t crowded[8];
    for(unsigned i=0;i<8;i++)assert(!pthread_create(&crowded[i],NULL,overflow_viewer,(void*)(uintptr_t)i));
    for(unsigned i=0;i<8;i++){
        void *seen=NULL;
        assert(!pthread_join(crowded[i],&seen) && seen==result[0]);
    }
    assert(fell_back==4);
    stale=1;vp=NULL;
    assert(apfs_vget(&mount_data,FILE_ID,&vp,0)==EAGAIN && !vp && failed_gets==4);
    stale=0;
    reclaim_now=1;
    vp=observe(2);validate(vp,2);vnode_put(vp);
    assert(!reclaim_now && failed_gets==5);
    release_all();
    const uint64_t ordinary[]={2,FILE_ID+1,FILE_ID+2};
    for(unsigned i=0;i<3;i++){
        assert(!apfs_vget(&mount_data,ordinary[i],&vp,0) && !vp->multi);
        vnode_put(vp);
        reclaim_now=1;
        assert(!apfs_vget(&mount_data,ordinary[i],&vp,0) && !vp->multi);
        assert(!reclaim_now && failed_gets==6+i);
        vnode_put(vp);
    }
    release_all();
    return 0;
}
"""


def mock_source(dest):
    vfs = (dest/'apfs_vfsops.c').read_text()
    ops = (dest/'apfs_vnops.c').read_text()
    lib = (dest/'apfs_lib.c').read_text()
    header = (dest/'apfs_lib.h').read_text()
    apfs = (dest/'apfs.h').read_text()
    return (MOCK + section(header, 'struct apfs_origin {', 'int apfs_link_file(')
            + section(apfs, 'struct apfs_origins {', '/* The private part')
            + section(lib, 'static int\napfs_drec_link(', 'static int\napfs_readdir_internal')
            + section(lib, 'int\napfs_link_file(', 'int\napfs_path_lookup(')
            + section(vfs, 'static uint32_t\napfs_hash_index', '/* A synthetic directory by where')
            + section(vfs, 'static int\napfs_vget(', 'static int\napfs_vfs_getattr')
            + 'static void attributes(struct apfs_node *an,struct vnode_attr *vap){\n'
            + 'struct apfs_inode ino=an->an_ino;\n'
            + section(ops, '\tVATTR_RETURN(vap, va_fileid,', '\tVATTR_RETURN(vap, va_fsid,')
            + '}\n' + CASES)


@unittest.skipUnless(CC, 'C compiler required')
class Links(unittest.TestCase):
    def test_record_and_vnode_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = stage(root)
            source = root/'links.c'
            source.write_text(mock_source(dest))
            binary = root/'links.exe'
            subprocess.run([CC, '-std=gnu11', '-pthread', '-O2', '-Wall', '-Wextra', '-Werror',
                            '-Wno-unused-parameter', '-Wno-sign-compare', source, '-o', binary], check=True)
            subprocess.run([binary], timeout=15, check=True)


def stage(root):
    archive = subprocess.check_output(['git', '-C', REPO, 'archive', BUILD['REV'], BUILD['REL']])
    with tarfile.open(fileobj=io.BytesIO(archive)) as tf:
        tf.extractall(root/'src', filter='data')
    dest = root/'staged'
    BUILD['stage'](root/'src'/BUILD['REL'], dest, ROOT)
    return dest


VOLUME = r"""
#include <assert.h>
#include <sys/stat.h>
#include <unistd.h>
#include <fcntl.h>
#include "apfs_lib.c"
#include "reserved.h"
static int disk(void *ctx,uint64_t off,void *buf,size_t len){
    return pread(*(int*)ctx,buf,len,off)==(ssize_t)len?0:EIO;
}
int main(int argc,char **argv){
    assert(argc==2);
    int fd=open(argv[1],O_RDONLY|O_NOFOLLOW);
    struct stat st;
    assert(fd>=0 && !fstat(fd,&st) && S_ISREG(st.st_mode));
    struct apfs_dev dev={&fd,st.st_size,disk,disk,NULL};
    struct apfs_nx nx;
    struct apfs_vol vol;
    assert(!apfs_nx_open(&nx,&dev) && !apfs_vol_open(&nx,0,&vol));
    struct apfs_cursor cur;
    struct apfs_rec rec;
    size_t files=0,links=0,maps=0,expected=0;
    int rc;
    assert(!apfs_seek(&vol.tree,0,0,&cur));
    while(!(rc=apfs_cursor_next(&cur,&rec))){
        uint64_t id=rec.obj_id;
        if(rec.type==APFS_TYPE_INODE && rec.val && rec.val_len>=92 &&
           (le16(rec.val+80)&APFS_S_IFMT)==APFS_S_IFREG && le32(rec.val+56)>1){
            uint64_t parent=le64(rec.val);
            expected+=le32(rec.val+56);
            struct apfs_origin o={0};
            assert(!apfs_link_origin(&vol,id,0,parent,NULL,0,&o));
            assert(o.parent==parent && parent<APFS_SYNTH_BASE && o.link<APFS_SYNTH_BASE);
            ++files;
        }else if(rec.type==APFS_TYPE_SIBLING_LINK){
            assert(rec.key_len==16 && rec.val && rec.val_len>=12);
            uint64_t link=le64(rec.key+8),parent=le64(rec.val),file;
            assert(parent<APFS_SYNTH_BASE && link<APFS_SYNTH_BASE);
            struct apfs_origin o={0},by_name={0};
            assert(!apfs_link_file(&vol,link,&file) && file==id);
            assert(!apfs_link_origin(&vol,file,link,0,NULL,0,&o));
            assert(!apfs_link_origin(&vol,file,0,o.parent,o.name,strlen(o.name),&by_name));
            assert(o.link==link && o.parent==parent && by_name.link==link);
            if(!strcmp(o.name,"ClockPosterExtension"))
                printf("ClockPoster file=%lu parent=%lu sibling=%lu\n",file,parent,link);
            ++links;
        }else if(rec.type==APFS_TYPE_SIBLING_MAP){
            uint64_t file;
            assert(id<APFS_SYNTH_BASE && !apfs_link_file(&vol,id,&file));
            ++maps;
        }
    }
    assert(rc==ENOENT && files && links==maps && links==expected);
    printf("multi=%zu sibling_links=%zu sibling_maps=%zu reserved_id_violations=0\n",files,links,maps);
    apfs_nx_close(&nx);
    close(fd);
}
"""


def check_volume(path):
    """Explicit optional Linux check against an unmounted system volume image."""
    if not path.is_file() or path.is_symlink():
        raise ValueError('supply a regular system volume image')
    with tempfile.TemporaryDirectory() as tmp:
        dest = stage(Path(tmp))
        reserved = next(line for line in (dest/'apfs.h').read_text().splitlines()
                        if line.startswith('#define APFS_SYNTH_BASE '))
        (dest/'reserved.h').write_text(reserved + '\n')
        (dest/'volume.c').write_text(VOLUME)
        subprocess.run([CC, '-g', '-O1', '-ffunction-sections', '-fdata-sections',
                        '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                        '-I.', 'volume.c', '-l:libdeflate.so.0', '-Wl,--gc-sections',
                        '-lz', '-lcrypto', '-o', 'volume'], cwd=dest, check=True)
        digest = hashlib.sha256((ROOT/'package/storage/Nx769jApfsLinks.patch').read_bytes()).hexdigest()
        print('APFS reference', BUILD['REV'], 'patch SHA-256', digest, flush=True)
        subprocess.run([dest/'volume', path.absolute()], cwd=dest, check=True)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--volume-check':
        check_volume(Path(sys.argv[2]))
    else:
        unittest.main()
