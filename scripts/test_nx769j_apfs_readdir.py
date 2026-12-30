"""Exercise the staged VNOP_READDIR and optionally a read-only 24A446 root."""
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import sys
import tempfile
import unittest

links = runpy.run_path(str(Path(__file__).with_name('test_nx769j_apfs_links.py')))

HOST = r"""
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <fcntl.h>
#include "apfs_lib.h"
#ifdef _WIN32
#define caddr_t char *
#define off_t int64_t
#define ino_t uint32_t
#define bzero(p,n) memset(p,0,n)
#define eof at_eof
#endif
#define MAXNAMLEN 255
#define MAXPATHLEN 1024
#define VNODE_READDIR_EXTENDED 1
#define VNODE_READDIR_REQSEEKOFF 2
#define VNODE_READDIR_SEEKOFF32 4
#define VNODE_READDIR_NAMEMAX 8
#define DT_DIR 4
#define APFS_SYNTH_BASE (APFS_OBJ_ID_MASK-4095)
#define APFS_VP(v) (v)
#define APFS_VP_MOUNT(v) ((v)->mount)
#define vnode_isdir(v) (!(v)->regular)
static bool no_memory;
static bool userspace, fail_batch;
static unsigned batches, moves, locked_moves;
static size_t batch_size;
#define uio_isuserspace(u) userspace
#define kalloc_data(n,f) batch_alloc(n)
#define kfree_data(p,n) batch_free(p,n)
static inline void *batch_alloc(size_t n) {
    assert(!batches && n && n<=32768);
    if (fail_batch) return NULL;
    batches++; batch_size=n;
    return malloc(n);
}
static inline void batch_free(void *p,size_t n) {
    assert(p && batches==1 && n==batch_size);
    batches--; free(p);
}
#define kalloc_type(t,f) (no_memory ? NULL : calloc(1,sizeof(t)))
#define kfree_type(t,p) free(p)
#define d_fileno d_ino
typedef int64_t user_ssize_t;
struct dirent { uint32_t d_ino; uint16_t d_reclen; uint8_t d_type,d_namlen; char d_name[256]; };
struct direntry { uint64_t d_ino,d_seekoff; uint16_t d_reclen,d_namlen; uint8_t d_type; char d_name[1024]; };
struct apfs_mount { struct apfs_vol am_vol; unsigned am_nsynth;
    struct { uint64_t parent,id; char name[32]; } am_synth[1]; };
typedef struct apfs_node { struct apfs_mount *mount; uint64_t an_id,an_parent; bool regular; } *vnode_t;
struct uio { off_t offset; int resid,fail; unsigned used; unsigned char data[4096]; };
struct vnop_readdir_args { vnode_t a_vp; struct uio *a_uio; int a_flags; int *a_eofflag,*a_numdirent; };
#define uio_offset(u) ((u)->offset)
#define uio_setoffset(u,n) ((u)->offset=(n))
#define uio_resid(u) ((u)->resid)
static int locked;
static void apfs_lock(struct apfs_mount *m){assert(!locked); locked=1;}
static void apfs_unlock(struct apfs_mount *m){assert(locked); locked=0;}
static int uiomove(char *data,int n,struct uio *u) {
    assert(n>0 && n<=u->resid && u->used+n<=sizeof(u->data));
    moves++;
    if (userspace) {
        assert(!locked);
        /* Simulate a copyout fault entering the same mount's pager. */
        struct apfs_mount pager={0};
        apfs_lock(&pager); apfs_unlock(&pager);
    } else if (locked) locked_moves++;
    if (u->fail && (userspace || u->used)) { ++u->offset; return EFAULT; }
    memcpy(u->data+u->used,data,n);
    u->used+=n; u->offset+=n; u->resid-=n;
    return 0;
}
"""

COMMON = r"""
static struct apfs_mount mount_data;
static struct apfs_node node={&mount_data,2,2,false};
static struct uio io;
static int count,eof;
static int page(off_t cookie,int size,int flags,int fail) {
    io=(struct uio){cookie,size,fail,0,{0}};
    count=eof=-1;
    moves=locked_moves=0;
    struct vnop_readdir_args args={&node,&io,flags,&eof,&count};
    int error=apfs_vnop_readdir(&args);
    assert(!locked && !batches);
    return error;
}
static struct direntry entry(unsigned pos) {
    struct direntry d={0};
    assert(pos+21<=io.used);
    memcpy(&d,io.data+pos,21);
    assert(d.d_reclen%8==0 && d.d_reclen<=sizeof(d) && pos+d.d_reclen<=io.used);
    assert(d.d_namlen && d.d_namlen<1024 && 21+d.d_namlen<d.d_reclen);
    memcpy(&d,io.data+pos,d.d_reclen);
    assert(strlen(d.d_name)==d.d_namlen);
    for(unsigned i=21+d.d_namlen;i<d.d_reclen;i++) assert(io.data[pos+i]==0);
    return d;
}
"""

CASES = r"""
static int fault;
static const uint64_t id=UINT64_C(0x0fffffff000874fd);
static const char *filename="Info.plist";
static bool bad_nul;
int apfs_seek(struct apfs_btree *tree,uint64_t dir,uint8_t type,struct apfs_cursor *cur) {
    assert(locked && dir==2 && type==APFS_TYPE_DIR_REC);
    cur->done=false;
    return 0;
}
int apfs_cursor_next(struct apfs_cursor *cur,struct apfs_rec *rec) {
    static uint8_t key[1100],val[18];
    if (fault) return fault;
    if (cur->done) return ENOENT;
    cur->done=true;
    uint32_t n=strlen(filename)+1, off=mount_data.am_vol.hashed_names ? 12 : 10;
    memcpy(key+8,&n,4);
    memcpy(key+off,filename,n);
    if (bad_nul) key[off+n-1]='x';
    memcpy(val,&id,8);
    val[16]=8;
    *rec=(struct apfs_rec){key,off+n,val,sizeof(val),2,APFS_TYPE_DIR_REC};
    return 0;
}
int main(void) {
    assert(!page(0,4096,3,0) && count==3 && eof);
    assert(locked_moves==1 && moves==3);
    userspace=true;
    assert(!page(0,4096,3,0) && count==3 && eof);
    assert(moves==1 && !locked_moves);
    assert(!page(0,65536,3,0) && batch_size==32768 && count==3 && io.offset==44);
    assert(!page(0,4096,0,0) && count==3 && eof && moves==1 && io.offset==44);
    assert(page(0,0,3,0)==EINVAL && !moves && !count && !eof);
    fail_batch=true;
    assert(page(0,4096,3,0)==ENOMEM && !moves && !count && !eof);
    fail_batch=false;
    fault=EIO;
    assert(page(0,4096,3,0)==EIO && !moves && !count && !eof && !io.offset);
    fault=0;
    assert(page(12,4096,3,1)==EFAULT && moves==1 && !count && !eof && io.offset==12);
    assert(!page(12,32,3,0) && moves==1 && count==1 && !eof && io.offset==24);
    assert(page(24,1,3,0)==EINVAL && !moves && !count && !eof && io.offset==24);
    assert(!page(24,4096,3,0) && moves==1 && count==1 && eof && entry(0).d_ino==id);
    assert(!page(44,4096,3,0) && !moves && !count && eof && io.offset==44);
    userspace=false;
    assert(!page(0,4096,3,0) && count==3 && eof);
    struct direntry dot=entry(0), parent=entry(dot.d_reclen);
    struct direntry info=entry(dot.d_reclen+parent.d_reclen);
    assert(dot.d_seekoff==12 && parent.d_seekoff==24 && info.d_seekoff==44);
    assert(info.d_ino==id && io.offset==44 && info.d_type==8 && !strcmp(info.d_name,"Info.plist"));
    assert(!page(0,dot.d_reclen,1,0) && count==1 && !eof && io.offset==12);
    assert(!page(12,parent.d_reclen,3,0) && count==1 && !eof && io.offset==24);
    assert(page(24,info.d_reclen-1,3,0)==EINVAL && !io.used && io.offset==24 && !eof);
    assert(!page(24,info.d_reclen,7,0) && eof && count==1 && entry(0).d_ino==id);
    assert(!page(44,512,3,0) && eof && !count && !io.used && io.offset==44);
    assert(!page(24,20,0,0) && count==1 && eof && io.offset==44);
    struct dirent old={0};
    memcpy(&old,io.data,io.used);
    assert(old.d_ino==(uint32_t)id && !strcmp(old.d_name,"Info.plist"));
    assert(page(0,1,0,0)==EINVAL && !eof && !count);
    assert(page(0,512,2,0)==EINVAL && !io.used);
    assert(page(-1,512,3,0)==EINVAL && !io.used);
    assert(page(13,512,3,0)==EINVAL && !io.used);
    assert(page((off_t)UINT32_MAX+1,512,7,0)==EOVERFLOW && !io.used && !count && !eof);
    no_memory=true;
    assert(page(0,512,3,0)==ENOMEM && !io.used && !count && !eof);
    assert(!page(0,512,0,0) && count==3 && eof);
    no_memory=false;
    struct apfs_rd_ctx rc={.rd_uio=&io,.rd_pos=INT64_MAX-1};
    assert(apfs_vnop_readdir_one(&rc,"name",4,id,8)==EOVERFLOW);
    rc.rd_pos=UINT32_MAX-2;
    rc.rd_seek32=true;
    assert(apfs_vnop_readdir_one(&rc,"name",4,id,8)==EOVERFLOW);
    assert(apfs_vnop_readdir_one(&rc,"bad/name",8,id,8)==EIO);
    assert(apfs_vnop_readdir_one(&rc,"x\0y",3,id,8)==EIO);
    assert(page(0,512,3,1)==EFAULT && io.offset==12 && count==1 && !eof);
    fault=EIO;
    assert(page(0,512,3,0)==EIO && io.offset==24 && count==2 && !eof);
    fault=EEXIST;
    assert(page(24,512,3,0)==EEXIST && !count && !eof);
    fault=0;
    char name[1025];
    filename=name;
    const unsigned lengths[]={255,256,1022,1023};
    for(unsigned i=0;i<4;i++) {
        userspace=i%2;
        unsigned n=lengths[i];
        mount_data.am_vol.hashed_names=n<1023;
        memset(name,'x',n);
        name[n-2]=(char)0xc3; name[n-1]=(char)0xa9; name[n]=0;
        unsigned wire=(sizeof(struct direntry)+n-1023+7)&~7u;
        assert(page(24,wire-1,3,0)==EINVAL && io.offset==24 && !io.used);
        assert(!page(24,wire,3,0) && eof && count==1 && io.used==wire);
        struct direntry d=entry(0);
        assert(d.d_ino==id && d.d_namlen==n && !memcmp(d.d_name,name,n+1));
        assert(!page(d.d_seekoff,wire,3,0) && eof && !count);
        assert(!page(24,264,0,0) && eof && count==(n==255));
        if (n==255) assert(io.used==264 && !memcmp(io.data+8,name,256));
        else assert(!io.used);
    }
    memset(name,'x',1024); name[1024]=0;
    assert(page(24,4096,3,0)==EIO && !eof);
    filename="Info.plist";
    bad_nul=true;
    assert(page(24,4096,3,0)==EIO && !eof);
    bad_nul=false;
    mount_data.am_nsynth=1;
    mount_data.am_synth[0].parent=2;
    mount_data.am_synth[0].id=APFS_SYNTH_BASE;
    strcpy(mount_data.am_synth[0].name,"alias");
    assert(!page(44,512,3,0) && count==1 && eof && entry(0).d_ino==APFS_SYNTH_BASE);
    node.regular=true;
    assert(page(0,512,3,0)==ENOTDIR && !io.used);
    puts("PASS full IDs, legacy, cookies, short reads, synthetic, errors");
}
"""

VOLUME = r"""
static int disk(void *ctx,uint64_t off,void *out,size_t n) {
    return pread(*(int *)ctx,out,n,off)==(ssize_t)n ? 0 : EIO;
}
static uint64_t apps[52];
static unsigned scan(uint64_t dir,uint64_t parent,bool root) {
    node.an_id=dir; node.an_parent=parent;
    off_t cookie=0;
    unsigned found=0;
    do {
        assert(!page(cookie,512,3,0));
        unsigned pos=0;
        for(int i=0;i<count;i++) {
            struct direntry d=entry(pos);
            pos+=d.d_reclen;
            assert(d.d_seekoff>(uint64_t)cookie);
            cookie=d.d_seekoff;
            if(root ? (d.d_namlen<5 || strcmp(d.d_name+d.d_namlen-4,".app"))
                    : strcmp(d.d_name,"Info.plist")) continue;
            uint64_t actual;
            uint8_t kind;
            assert(!apfs_lookup(&mount_data.am_vol,dir,d.d_name,d.d_namlen,&actual,&kind));
            assert(actual==d.d_ino && actual>UINT32_MAX && kind==d.d_type);
            assert(kind==(root ? APFS_DT_DIR : APFS_DT_REG));
            if(root) {
                assert(found<52);
                for(unsigned j=0;j<found;j++) assert(apps[j]!=actual);
                apps[found]=actual;
            }
            printf("%016llx / %s %016llx\n",(unsigned long long)dir,d.d_name,(unsigned long long)actual);
            found++;
        }
        assert(pos==io.used && io.offset==cookie && (count || eof));
    } while(!eof);
    return found;
}
int main(int argc,char **argv) {
    assert(argc==2);
    int fd=open(argv[1],O_RDONLY|O_NOFOLLOW);
    struct stat st;
    assert(fd>=0 && !fstat(fd,&st) && S_ISREG(st.st_mode));
    struct apfs_dev dev={&fd,st.st_size,disk,disk,NULL};
    struct apfs_nx nx;
    assert(!apfs_nx_open(&nx,&dev) && !apfs_vol_open(&nx,0,&mount_data.am_vol));
    const uint8_t uuid[]={0xe3,0xf4,0xae,0xd0,0x44,0x54,0x4d,0x5b,0x83,0x3c,0xe2,0x7e,0x99,0xc4,0xf6,0x7b};
    assert(!memcmp(mount_data.am_vol.volume_uuid,uuid,sizeof(uuid)));
    uint64_t dir,parent;
    uint8_t kind;
    assert(!apfs_path_lookup(&mount_data.am_vol,"/private/var",&parent,&kind));
    assert(!apfs_lookup(&mount_data.am_vol,parent,"staged_system_apps",18,&dir,&kind));
    assert(scan(dir,parent,true)==52);
    for(unsigned i=0;i<52;i++) assert(scan(apps[i],dir,false)==1);
#ifdef CHECK_USER_COPYOUT
    uint64_t previous[52];
    memcpy(previous,apps,sizeof(apps));
    userspace=true;
    assert(scan(dir,parent,true)==52 && !memcmp(previous,apps,sizeof(apps)));
    for(unsigned i=0;i<52;i++) assert(scan(apps[i],dir,false)==1);
    puts("PASS kernel and user copyout paths agree");
#endif
    apfs_nx_close(&nx);
    close(fd);
    puts("PASS 52 staged bundles and 52 Info.plist IDs above UINT32_MAX");
}
"""


def exercise(volume=None):
    with tempfile.TemporaryDirectory() as tmp:
        dest = links['stage'](Path(tmp))
        vnops = (dest/'apfs_vnops.c').read_text()
        code = links['section'](vnops, '#define APFS_DIRSIZ', 'static int\napfs_vnop_readlink')
        source = dest/'readdir.c'
        lib = (dest/'apfs_lib.c').read_text()
        parser = (links['section'](lib, 'static inline uint16_t\nle16(', 'static inline uint32_t\nbe32(')
                  + links['section'](lib, 'static int\napfs_drec_link(', 'struct lookup_ctx {'))
        source.write_text(HOST + code + COMMON + (VOLUME if volume else parser + CASES))
        extra = ['-DCHECK_USER_COPYOUT', dest/'apfs_lib.c', dest/'apfs_zbitmap.c',
                 '-l:libdeflate.so.0', '-lz', '-lcrypto'] if volume else []
        binary = dest/'readdir.exe'
        subprocess.run([links['CC'], '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-Wno-unused-parameter', '-Wno-sign-compare', *shlex.split(os.getenv('CFLAGS', '')),
                        '-UNDEBUG', source, *extra, '-o', binary], check=True)
        subprocess.run([binary, *([volume] if volume else [])], cwd=dest, check=True, timeout=120)


@unittest.skipUnless(links['CC'], 'C compiler required')
class Readdir(unittest.TestCase):
    def test_directory_stream(self):
        exercise()


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--volume-check':
        path = Path(sys.argv[2])
        if not path.is_file() or path.is_symlink():
            raise ValueError('supply a regular unmounted 24A446 root image')
        exercise(path.absolute())
    else:
        unittest.main()
