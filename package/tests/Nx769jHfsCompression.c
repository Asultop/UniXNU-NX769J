// Host-only tests of the exact callback and shim, never a kernel image.
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <assert.h>
#include <string.h>
#include <pthread.h>
#include <stdatomic.h>
#include <sys/types.h>
#include <openssl/sha.h>
#define NX769J_HFS_SHADOW 1
#define NX769J_RESIDENT_IO 1
#define XATTR_NODEFAULT 0x10
#define XATTR_RESOURCEFORK_NAME "com.apple.ResourceFork"
#define DECMPFS_MAGIC 0x636d7066
#define MAX_DECMPFS_XATTR_SIZE 3802
#define DECMPFS_REGISTRATION_VERSION_V3 3
#define MNT_JOURNALED 0x800000
#define Z_WAITOK 1
typedef int64_t user_ssize_t;
typedef int vfs_context_t;
static int decmpfs_ctx=33;
struct mount { uint64_t id;unsigned flags;const char *f_fstypename;};
typedef struct mount *mount_t;
struct vnode { mount_t mp; unsigned named; uint8_t *fork; size_t n; };
typedef struct vnode *vnode_t;
#define vfs_mount_id(m) ((m)->id)
#define vfs_flags(m) ((m)->flags)
#define vfs_statfs(m) (m)
#define vnode_isreg(p) ((p)!=NULL)
#define vnode_isnamedstream(p) ((p)->named)
#define vnode_mount(p) ((p)->mp)
typedef struct {uint8_t bytes[16];} decmpfs_disk_header;
typedef struct __attribute__((packed)){
    uint32_t attr_size,compression_magic,compression_type;
    uint64_t uncompressed_size;
    uint8_t attr_bytes[];
} decmpfs_header;
typedef struct {void *buf;user_ssize_t size;} decmpfs_vector;
#define decmpfs_get_uncompressed_size(h) ((h)->uncompressed_size)
typedef struct {
    int decmpfs_registration;
    int (*validate)(vnode_t,vfs_context_t,decmpfs_header *);
    void *adjust_fetch;
    int (*fetch)(vnode_t,vfs_context_t,decmpfs_header *,off_t,user_ssize_t,int,decmpfs_vector *,uint64_t *);
    void *free_data,*get_flags;
} decmpfs_registration;
static decmpfs_registration *slots[256];
static int register_decmpfs_decompressor(unsigned kind,decmpfs_registration *reg){
    assert(kind<256 && reg && reg->decmpfs_registration==3 && reg->fetch && reg->validate);
    if(slots[kind])return EEXIST;
    slots[kind]=reg;return 0;
}
static int unregister_decmpfs_decompressor(unsigned kind,decmpfs_registration *reg){
    if(slots[kind]!=reg)return EEXIST;
    slots[kind]=NULL;return 0;
}
static atomic_int live;
static _Thread_local int fail,reads,fail_at;
static void *kalloc_data(size_t n,int flags) {
    assert(n<=140000 && flags==Z_WAITOK);
    if(fail==1)return NULL;
    void *p=malloc(n);assert(p);live++;return p;
}
static void kfree_data(void *p,size_t n){assert(p && n<=140000 && live>0);live--;free(p);}
struct uio {off_t off;uint8_t *p;uint32_t left;};
typedef struct uio *uio_t;
#define UIO_STACKBUF(name,n) struct uio name[1]
#define UIO_SYSSPACE 1
#define UIO_READ 0
#define CAST_USER_ADDR_T(p) ((uintptr_t)(p))
#define uio_offset(u) ((u)->off)
#define uio_resid(u) ((u)->left)
static uio_t uio_createwithbuffer(int n,uint32_t off,int space,int rw,void *buffer,size_t sz) {
    assert(n==1 && space==UIO_SYSSPACE && rw==UIO_READ && sz==sizeof(struct uio));
    if(fail==2)return NULL;
    struct uio *u=buffer;u->off=off;return u;
}
static int uio_addiov(uio_t u,uintptr_t p,uint32_t n) {
    assert(u && p && n<=65537);
    u->p=(uint8_t*)p;u->left=n;
    return fail==3?EINVAL:0;
}
static int vn_getxattr(vnode_t vp,const char *key,uio_t u,size_t *n,int flags,int ctx) {
    assert(flags==XATTR_NODEFAULT && !strcmp(key,XATTR_RESOURCEFORK_NAME) && ctx==decmpfs_ctx);
    if(!u){if(fail==4)return ENOENT; if(fail==10)return ENOSPC; if(fail==11)return EAGAIN;*n=vp->n;return 0;}
    reads++;
    if(fail_at && reads==fail_at)return EIO;
    assert(u->off>=0 && (uint64_t)u->off+u->left<=vp->n);
    if(fail==5)return EACCES;
    if(fail==8)return ENOSPC;
    if(fail==9)return EAGAIN;
    uint32_t take=u->left-(fail==6);
    memcpy(u->p,vp->fork+u->off,take);u->off+=take;u->left-=take;
    if(fail==7)u->off++;
    return 0;
}
extern size_t lz4raw_decode_buffer(uint8_t *,size_t,const uint8_t *,size_t,void *);
#define NX769J_HFS_BV4 1
static uint32_t nx769j_hfs_bv4_fileid(vnode_t vp) { assert(vp);return 77; }
static int proc_selfpid(void) { return 123; }
static void proc_selfname(char *buf, int len) { snprintf(buf,len,"fixture"); }
#include "Nx769jHfsCompression.inc"

struct request {vnode_t vp;decmpfs_header *h;uint8_t *truth;uint32_t seed;};
static int get(struct request *r,int64_t off,int64_t n,int vecs,decmpfs_vector *io,uint64_t *got){
    return slots[r->h->compression_type==15?15:16]->fetch(r->vp,decmpfs_ctx,r->h,off,n,vecs,io,got);
}
static int random_slice(struct request *r,uint64_t offset,uint32_t n) {
    uint64_t got=42;
    uint8_t *bytes=malloc(n+2);assert(bytes);
    memset(bytes,0xcc,n+2);
    decmpfs_vector vec[4]={{bytes+1,n/3},{NULL,0},{bytes+1+n/3,n/3},{bytes+1+2*(n/3),n-2*(n/3)}};
    int e=get(r,(int64_t)offset,n,4,vec,&got);
    assert(e==0);
    uint64_t sz=r->h->uncompressed_size;
    uint64_t want=(offset>=sz)?0:sz-offset;
    if(want>n)want=n;
    assert(got==want && bytes[0]==0xcc && bytes[n+1]==0xcc);
    if(want)assert(!memcmp(bytes+1,r->truth+offset,want));
    for(uint32_t i=(uint32_t)want;i<n;i++)assert(bytes[i+1]==0xcc);
    free(bytes);return 0;
}
static void *worker(void *arg){
    struct request *r=arg;
    uint32_t seed=r->seed;
    for(unsigned i=0;i<32;i++){
        seed=seed*1664525u+1013904223u;
        uint64_t at=seed%(r->h->uncompressed_size+1);
        seed=seed*1664525u+1013904223u;
        random_slice(r,at,seed%100000u);
    }
    return NULL;
}
static void mutation(struct request *r){
    uint64_t got=42,sz=r->h->uncompressed_size;
    uint8_t *out=malloc(sz);assert(out);
    decmpfs_vector v={out,(int64_t)sz};
    assert(get(r,-1,1,1,&v,&got)==EINVAL && !got);
    assert(get(r,1,-1,1,&v,&got)==EINVAL && !got);
    assert(get(r,1,20,0,&v,&got)==EINVAL && !got);
    assert(get(r,1,20,65,&v,&got)==EINVAL && !got);
    assert(get(r,1,20,1,NULL,&got)==EINVAL && !got);
    assert(get(r,1,20,1,&v,NULL)==EINVAL);
    v.size=3;assert(get(r,1,4,1,&v,&got)==EINVAL && !got);
    v.size=-2;assert(get(r,1,4,1,&v,&got)==EINVAL && !got);v.size=(int64_t)sz;
    v.buf=NULL;assert(get(r,1,4,1,&v,&got)==EINVAL && !got);v.buf=out;
    struct mount wrong={77,MNT_JOURNALED,"hfs"};mount_t saved=r->vp->mp;
    r->vp->mp=NULL;assert(get(r,0,16,1,&v,&got)==ENOTSUP && !got);
    r->vp->mp=&wrong;assert(get(r,0,16,1,&v,&got)==ENOTSUP && !got);r->vp->mp=saved;
    r->vp->named=1;assert(get(r,0,16,1,&v,&got)==ENOTSUP && !got);r->vp->named=0;
    unsigned kind=r->h->compression_type;
    for(unsigned i=0;i<=256;i++)if(i!=15 && i!=16){
        r->h->compression_type=i;assert(get(r,0,16,1,&v,&got)==ENOTSUP && !got);
    }
    r->h->compression_type=kind;
    r->h->compression_magic^=1;assert(get(r,0,16,1,&v,&got)==ENOTSUP && !got);r->h->compression_magic^=1;
    uint32_t original=r->h->attr_size;
    r->h->attr_size=15;assert(get(r,0,16,1,&v,&got)==EINVAL && !got);
    r->h->attr_size=3803;assert(get(r,0,16,1,&v,&got)==EINVAL && !got);r->h->attr_size=original;
    r->h->uncompressed_size=UINT64_MAX;assert(get(r,0,16,1,&v,&got)==EINVAL && !got);
    r->h->uncompressed_size=0;assert(get(r,0,16,1,&v,&got)==EINVAL && !got);
    r->h->uncompressed_size=sz;
    fail=1;assert(get(r,0,16,1,&v,&got)==ENOMEM && !got);fail=0;
    if(kind==16){
        for(int i=2;i<=11;i++){
            const int expected[]={0,0,ENOMEM,EINVAL,ENOENT,EACCES,EIO,EIO,EIO,EIO,EIO,EIO};
            fail=i;assert(get(r,0,16,1,&v,&got)==expected[i] && !got);fail=0;
        }
        unsigned count=(sz+65535)/65536;
        for(unsigned i=1;i<=count+1;i++){
            fail_at=i;reads=0;assert(get(r,0,(int64_t)sz,1,&v,&got)==EIO && !got);fail_at=0;
        }
        r->vp->n--;assert(get(r,0,16,1,&v,&got)==EIO && !got);r->vp->n++;
        for(unsigned i=0;i<=count;i++){
            uint8_t *p=r->vp->fork+4*i;
            uint8_t old[4];memcpy(old,p,4);memset(p,0xff,4);
            assert(get(r,0,16,1,&v,&got)==EIO && !got);memcpy(p,old,4);
        }
    }
    uint32_t base=kind==15?0:nx_bv4_le(r->vp->fork);
    uint8_t *start=kind==15?r->h->attr_bytes:r->vp->fork+base;
    uint32_t span=kind==15?r->h->attr_size-16:nx_bv4_le(r->vp->fork+4)-base;
    for(unsigned i=0;i<16;i++){
        unsigned pos=i<12?i:span+i-16;
        start[pos]^=1;
        int err=get(r,0,16,1,&v,&got);
        assert((err==ENOTSUP || err==EIO) && !got);
        start[pos]^=1;
    }
    assert(!live);free(out);
}
int main(void){
    struct mount mp={45,MNT_JOURNALED,"hfs"};
    decmpfs_registration foreign={0};
    assert(!nx_bv4_mount);
    assert(nx769j_hfs_bv4_start(NULL)==EINVAL);
    struct mount bad={0,MNT_JOURNALED,"hfs"};
    assert(nx769j_hfs_bv4_start(&bad)==EINVAL);
    bad.id=77;bad.flags=0;assert(nx769j_hfs_bv4_start(&bad)==EINVAL);
    bad.flags=MNT_JOURNALED;bad.f_fstypename="apfs";assert(nx769j_hfs_bv4_start(&bad)==EINVAL);
    slots[16]=&foreign;assert(nx769j_hfs_bv4_start(&mp)==EEXIST && !slots[15] && slots[16]==&foreign);
    assert(!nx_bv4_mount);slots[16]=NULL;
    slots[15]=&foreign;assert(nx769j_hfs_bv4_start(&mp)==EEXIST && slots[15]==&foreign && !slots[16]);
    slots[15]=NULL;
    assert(nx769j_hfs_bv4_start(&mp)==0 && slots[15]==slots[16] && nx769j_hfs_bv4_start(&mp)==EALREADY);
    user_ssize_t len=4096;
    assert(nx_bv4_clip(3,4,&len)==0 && !len);
    len=4096;assert(nx_bv4_clip(3,3,&len)==0 && !len);
    len=4096;assert(nx_bv4_clip(3,2,&len)==0 && len==1);
    len=INT64_MAX;assert(nx_bv4_clip(1024,INT64_MAX,&len)==0 && !len);
    len=-1;assert(nx_bv4_clip(3,2,&len)==EINVAL);
    len=1;assert(nx_bv4_clip(3,-1,&len)==EINVAL);
    uint32_t id,n,fsize,seen=0,frames=0;
    while(fread(&id,4,1,stdin)==1){
        assert(fread(&n,4,1,stdin)==1 && n>=16 && n<=3802);
        assert(fread(&fsize,4,1,stdin)==1 && fsize<=(4<<20));
        struct vnode node={.mp=&mp,.fork=fsize?malloc(fsize):NULL,.n=fsize};
        decmpfs_header *h=malloc(n+4);assert(h);
        h->attr_size=n;
        assert(fread(&h->compression_magic,1,n,stdin)==n);
        assert(!fsize || fread(node.fork,1,fsize,stdin)==fsize);
        uint8_t expected[32];assert(fread(expected,1,32,stdin)==32);
        assert(h->uncompressed_size<=(4<<20));
        size_t sz=(size_t)h->uncompressed_size;
        uint8_t *data=malloc(sz);assert(data);
        struct request r={&node,h,data,id};
        assert(nx_bv4_validate(&node,decmpfs_ctx,h)==0);
        assert(nx_bv4_validate(&node,11,h)==ENOTSUP);
        decmpfs_vector vec={data,(int64_t)sz};uint64_t got=0;
        assert(!get(&r,0,(int64_t)sz,1,&vec,&got) && got==sz);
        uint8_t digest[32];assert(SHA256(data,sz,digest)==digest && !memcmp(digest,expected,32));
        random_slice(&r,0,0);random_slice(&r,0,1);random_slice(&r,sz,4096);
        random_slice(&r,INT64_MAX,64);random_slice(&r,sz-1,65536);
        for(size_t i=65536;i<sz;i+=65536)random_slice(&r,i-17,41);
        pthread_t t[4];struct request all[4];
        for(unsigned i=0;i<4;i++){
          all[i]=(struct request){&node,h,data,id+i};
          assert(!pthread_create(&t[i],NULL,worker,&all[i]));
        }
        for(unsigned i=0;i<4;i++)assert(!pthread_join(t[i],NULL));
        assert(!live);
        mutation(&r);
        frames+=(uint32_t)((sz+65535)/65536);
        printf("PASS inode=%u type=%d bytes=%zu full digest, boundary and vector tests\n",id,h->compression_type,sz);
        free(node.fork);free(data);free(h);seen++;
    }
    assert(!ferror(stdin) && feof(stdin) && seen && frames && !live);
    printf("PASS files=%u pieces=%u concurrent=%u registration retry, EOF, errors and vectors\n",
        seen,frames,128*seen);
    return 0;
}
