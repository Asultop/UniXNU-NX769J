# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Run the real AIR installer against synthetic records and an in-memory VFS.

Only the compiler and the fixture executable use a temporary directory. The
fixture never reads a capture, a private include, a rollback or a device.
"""
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import tempfile
import unittest

if __package__:
    from . import nx769j_gpu_air_header as header
    from . import test_nx769j_widget_ls_shadow as widget
    from .test_nx769j_gpu_air_seed import sample
else:
    import nx769j_gpu_air_header as header
    import test_nx769j_widget_ls_shadow as widget
    from test_nx769j_gpu_air_seed import sample


FLAGS = [*widget.FLAGS, widget.GROW, '-DNX769J_AIR_SEED=1']
INSTALL = widget.STORAGE / 'Nx769jAirSeed.inc'


def function(source, name):
    start = source.index('static int\n' + name + '(')
    return source[start:source.index('\n}', start) + 2]


def fixture(blobs):
    # Reuse the VFS types, shadow state and counted vnode references. The
    # mutable tree below replaces the original fixture's four fixed LS slots.
    vfs = widget.VFS
    types = vfs[:vfs.index('static struct node dirs[')]
    access = vfs[vfs.index('#define vnode_mount'):vfs.index('static int vnode_lookupat(')]
    attrs = vfs[vfs.index('struct vnode_attr {'):vfs.index('static int vnode_getattr(')]
    attrs = attrs.replace('unsigned requested,supported;', 'unsigned requested,supported,va_type,va_vaflags;')
    flags = vfs[vfs.index('enum { LOOKUP='):vfs.index('struct nameidata {')]
    runtime = runpy.run_path(str(widget.SCRIPTS / 'test_nx769j_runtime.py'))['additions']()
    helpers = widget.INC.read_text(encoding='utf-8')
    helpers += (widget.STORAGE / 'Nx769jWidgetLsCommon.inc').read_text(encoding='utf-8')
    names = ','.join(f'"{blob[64:96].hex()}.nmir3"' for blob in blobs)
    return '\n'.join((types, DECLARATIONS, access, attrs, flags,
                      'static const char *const final_names[] = {' + names + '};',
                      MOCK, function(runtime, 'nx769j_ram_child'),
                      function(helpers, 'nx_widget_mount'), function(helpers, 'nx_widget_expect'),
                      INSTALL.read_text(encoding='utf-8'), TESTS))


DECLARATIONS = r'''
#include <stddef.h>
#include "Nx769jHfsWindow.h"
static struct node dev;
static unsigned refs, state, opened, held, attempts;
static bool active;
static int budget;
static uint8_t scratch[4096];
'''


MOCK = r'''
enum { CREATE=64, OP_MKDIR=128, LOCKPARENT=256, WILLBEDIR=512, VA_EXCLUSIVE=1024,
       VDIR=DIR_NODE, VREG=FILE_NODE, KAUTH_VNODE_WRITE_DATA=8, UIO_WRITE=3 };
#define VATTR_SET(a,k,v) ((a)->k=(v))
#define CAST_USER_ADDR_T(p) ((user_addr_t)(p))
#define TEMP ".nx769j-air.tmp"
struct componentname { const char *name; };
struct nameidata {
    vnode_t ni_dvp, ni_vp;
    struct componentname ni_cnd;
    unsigned ni_flag, op, action;
    bool authorized;
};
struct renameatx_np_args { int fromfd,tofd; user_addr_t from,to; unsigned flags; };
#define NDINIT(nd,what,operation,flags,seg,path,ctx) do { \
    assert((ctx)==11 && (seg)==UIO_SYSSPACE); \
    *(nd)=(struct nameidata){.ni_cnd={(const char *)(path)},.ni_flag=(flags), \
        .op=(operation),.action=(what)}; \
} while (0)

struct entry {
    struct node node;
    vnode_t parent;
    char name[80];
    unsigned mode, length, verified;
    uint8_t bytes[16384];
};
static struct entry tree[32];
static unsigned used, allocated, pending, created, writes, reads, published, copies;
static vnode_t root, cache, bound_dir, protected_file, untouched;
static unsigned protected_id;
static char protected_name[80];
static const char original[]="existing data";
static const char *const path[]={"mobile","Library","Caches","com.apple.backboardd","air-v3"};
static const unsigned ids[]={53,54,70,851,852};
static struct entry *entry(vnode_t vp) {
    assert(vp && vp!=&dev);
    return (struct entry *)vp;
}
static vnode_t find(vnode_t parent,const char *name) {
    assert(name && *name && !strchr(name,'/') && strcmp(name,".") && strcmp(name,".."));
    for(unsigned i=0;i<used;i++)
        if(tree[i].parent==parent && !strcmp(tree[i].name,name)) return &tree[i].node;
    return NULLVP;
}
static vnode_t add(vnode_t parent,const char *name,unsigned id,unsigned kind,unsigned mode) {
    assert(used<32 && strlen(name)<80 && (!parent || !find(parent,name)));
    struct entry *e=&tree[used++];
    e->parent=parent;
    e->node=(struct node){.mount=&m,.kind=kind,.id=id,.parent=parent?parent->id:1};
    strcpy(e->name,name);
    e->mode=mode;
    return &e->node;
}
static void protect(vnode_t dir,const char *name) {
    assert(!protected_file);
    protected_file=add(dir,name,9001,FILE_NODE,0644);
    protected_id=protected_file->id;
    strcpy(protected_name,name);
    struct entry *e=entry(protected_file);
    memcpy(e->bytes,original,sizeof(original));
    e->length=sizeof(original);
}
static int vnode_lookupat(const char *name,int flags,vnode_t *out,int ctx,vnode_t parent) {
    assert(parent->refs && vnode_isdir(parent) && ctx==11);
    assert(flags==(VNODE_LOOKUP_NOFOLLOW_ANY|VNODE_LOOKUP_NOCROSSMOUNT));
    if(IS("lookup-error") && parent==cache) return EIO;
    vnode_t v=find(parent,name);
    if(!v) return ENOENT;
    if(v->kind==SYMLINK_NODE) return ELOOP;
    if(IS("post-lookup-error") && published && !strcmp(name,final_names[0])) return EIO;
    *out=take(v);
    return 0;
}
static int vnode_getattr(vnode_t v,struct vnode_attr *a,int ctx) {
    assert(v->refs && ctx==11);
    a->supported=a->requested;
    a->va_fileid=a->va_linkid=v->id;
    a->va_parentid=v->parent;
    a->va_uid=a->va_gid=501;
    a->va_mode=entry(v)->mode;
    a->va_nlink=1;
    if(v==cache) {
        if(IS("attr-error")) return EIO;
        if(IS("unsupported-id")) a->supported&=~A_va_fileid;
        if(IS("unsupported-mode")) a->supported&=~A_va_mode;
        if(IS("wrong-owner")) a->va_uid=0;
        if(IS("wrong-group")) a->va_gid=0;
        if(IS("link-id")) ++a->va_linkid;
    }
    if(vnode_isreg(v)) {
        if(IS("hard-link")) ++a->va_nlink;
        if(IS("file-parent")) ++a->va_parentid;
        if(IS("file-mode")) a->va_mode=0600;
    }
    return 0;
}
static int vnode_authorize(vnode_t v,vnode_t parent,int action,int ctx) {
    assert(!parent && v->refs && ctx==11);
    if(vnode_isdir(v)) {
        assert(action==KAUTH_VNODE_SEARCH);
        if(IS("deny-search") && v==cache) return EACCES;
    } else {
        assert(action==(KAUTH_VNODE_READ_DATA|KAUTH_VNODE_WRITE_DATA));
        if(IS("deny-file")) return EACCES;
        if(IS("before-write")) active=false;
    }
    return 0;
}
static int namei(struct nameidata *nd) {
    bool dir=nd->op==OP_MKDIR;
    vnode_t parent=nd->ni_dvp;
    const char *name=nd->ni_cnd.name;
    assert(parent->refs && !pending && nd->action==CREATE && (dir || nd->op==OP_OPEN));
    assert(nd->ni_flag==(USEDVP|LOCKPARENT|NOCROSSMOUNT|NAMEI_NOFOLLOW_ANY|
                         NAMEI_RESOLVE_BENEATH|(dir?WILLBEDIR:0)));
    assert(dir ? strlen(name)==2 : !strcmp(name,TEMP));
    if(IS("namei-error") && !dir) return EIO;
    nd->ni_dvp=take(IS("parent-replaced") && !dir?cache:parent);
    if(IS("readonly-race") && !dir) m.ro=true;
    if(IS("covered-race") && !dir) parent->covered=true;
    vnode_t v=find(parent,name);
    if(v) nd->ni_vp=take(v);
    ++pending;
    return 0;
}
static void nameidone(struct nameidata *nd) {
    assert(pending==1 && nd->ni_dvp->refs);
    --pending;
}
static int authorize(vnode_t parent,struct componentname *c,struct vnode_attr *a,
                     int ctx,void *unused,bool dir) {
    struct nameidata *nd=(struct nameidata *)((char *)c - offsetof(struct nameidata,ni_cnd));
    assert(ctx==11 && !unused && parent->refs && nd->ni_dvp==parent && !nd->ni_vp);
    assert(a->va_type==(dir?VDIR:VREG) && a->va_mode==(dir?0755u:0644u));
    assert(a->va_uid==501 && a->va_gid==501 && a->va_vaflags==VA_EXCLUSIVE);
    if(dir?IS("deny-mkdir"):IS("deny-create")) return EACCES;
    nd->authorized=true;
    return 0;
}
#define vn_authorize_mkdir(p,c,a,x,u) authorize(p,c,a,x,u,true)
#define vn_authorize_create(p,c,a,x,u) authorize(p,c,a,x,u,false)
static int vn_create(vnode_t parent,vnode_t *out,struct nameidata *nd,struct vnode_attr *a,
                     int flags,int mode,void *status,int ctx) {
    const char *name=nd->ni_cnd.name;
    assert(pending && nd->authorized && nd->ni_dvp==parent && !flags && !mode && !status && ctx==11);
    assert(a->va_vaflags==VA_EXCLUSIVE && !*out && !find(parent,name));
    assert(active && !m.ro && (state&NX_UFS_SHADOW) && !(state&NX_UFS_PHYSICAL));
    if(IS("create-race") && a->va_type==VREG) { protect(parent,name);return EEXIST; }
    if(IS("create-null") && a->va_type==VREG) return 0;
    vnode_t v=add(parent,name,1000+used,a->va_type,a->va_mode);
    *out=take(v);
    ++created;
    if(vnode_isreg(v) && IS("named-stream")) v->stream=true;
    return IS("create-error") && vnode_isreg(v) ? EIO : 0;
}
static void *kalloc_data(size_t n,int flags) {
    assert(n==4096 && flags==Z_WAITOK && !allocated);
    if(IS("alloc-fail")) return NULL;
    ++allocated;
    return malloc(n);
}
static void kfree_data(void *p,size_t n) {
    assert(p && n==4096 && allocated==1);
    free(p);
    --allocated;
}
static int vn_rdwr(int rw,vnode_t v,char *buf,int n,unsigned off,int seg,int flags,
                   int cred,int *resid,int p) {
    struct entry *e=entry(v);
    assert(v!=protected_file && v->refs && vnode_isreg(v) && !strcmp(e->name,TEMP));
    assert(active && !m.ro && (state&NX_UFS_SHADOW) && !(state&NX_UFS_PHYSICAL));
    assert(cred==12 && p==1 && !flags && seg==UIO_SYSSPACE && resid && n>0);
    assert(off+(unsigned)n<=sizeof(e->bytes));
    *resid=0;
    if(rw==UIO_WRITE) {
        assert(!off && !e->length);
        ++writes;
        if(IS("write-error")) return EIO;
        if(IS("short-write") || (IS("second-short") && writes==2)) *resid=1;
        e->length=n-*resid;
        memcpy(e->bytes,buf,e->length);
    } else {
        assert(rw==UIO_READ && off==e->verified && n<=4096 && off+(unsigned)n<=e->length);
        ++reads;
        if(IS("read-error") && off==4096) return EIO;
        if(IS("short-read") && off+n==e->length) *resid=1;
        memcpy(buf,e->bytes+off,n-*resid);
        if(IS("bad-readback") && off==4096) buf[7]^=1;
        e->verified+=n-*resid;
        if(IS("before-publish") && e->verified==e->length) budget=0;
    }
    return 0;
}
static int copyout(const char *src,user_addr_t dst,size_t n) {
    assert(dst==(uintptr_t)scratch+0xc00 || dst==(uintptr_t)scratch+0xd00);
    assert(n==strlen(src)+1 && n<=71 && !strchr(src,'/'));
    if(++copies==2 && IS("copyout")) return EFAULT;
    memcpy((void *)dst,src,n);
    return 0;
}
static int open1(int ctx,struct nameidata *nd,int flags,struct vnode_attr *va,
                 void *a,void *b,int32_t *fd,int authfd) {
    assert(ctx==11 && nd->action==LOOKUP && nd->op==OP_OPEN && !strcmp(nd->ni_cnd.name,"."));
    assert(nd->ni_flag==(USEDVP|NOCROSSMOUNT|NAMEI_NOFOLLOW_ANY|NAMEI_RESOLVE_BENEATH));
    assert(flags==(O_RDONLY|O_DIRECTORY|O_NOFOLLOW_ANY|O_CLOEXEC));
    assert(va && !a && !b && authfd==AUTH_OPEN_NOAUTHFD && !opened && nd->ni_dvp->refs);
    if(IS("open-denied")) return EACCES;
    bound_dir=nd->ni_dvp;
    if(IS("late-target")) protect(bound_dir,final_names[0]);
    if(IS("changed-temp")) {
        strcpy(entry(find(bound_dir,TEMP))->name,"displaced");
        protect(bound_dir,TEMP);
    }
    *fd=17;
    ++opened;
    return 0;
}
static int file_vnode(int fd,vnode_t *out) {
    assert(fd==17 && opened==1 && !held);
    if(IS("bad-fd")) return EBADF;
    *out=IS("wrong-fd")?cache:bound_dir;
    ++held;
    return 0;
}
static void file_drop(int fd) { assert(fd==17 && held==1);--held; }
static int close_nocancel(int p,int cred,int fd) {
    assert(p==1 && cred==12 && fd==17 && !held && opened==1);
    --opened;
    return IS("close-error")?EIO:0;
}
static int renameatx_np(int p,struct renameatx_np_args *req,int32_t *result) {
    assert(p==1 && result && active && budget>0 && !m.ro && held==1 && opened==1);
    assert(req->fromfd==17 && req->tofd==17);
    assert(req->flags==(RENAME_EXCL|RENAME_NOFOLLOW_ANY|RENAME_RESOLVE_BENEATH));
    const char *from=(const char *)req->from,*to=(const char *)req->to;
    assert(!strcmp(from,TEMP) && published<3 && !strcmp(to,final_names[published]));
    assert(!strncmp(to,entry(entry(bound_dir)->parent)->name,2));
    assert(!strncmp(to+2,entry(bound_dir)->name,2));
    vnode_t v=find(bound_dir,from);
    struct entry *e=entry(v);
    assert(v!=protected_file && v->refs && e->length && e->verified==e->length);
    assert(!find(bound_dir,to));
    ++attempts;
    if(IS("rename-race")) { protect(bound_dir,to);return EEXIST; }
    if(IS("rename-error")) return EIO;
    strcpy(e->name,to);
    ++published;
    return IS("rename-late")?EIO:0;
}
'''


TESTS = r'''
static vnode_t leaf(unsigned index,bool make) {
    vnode_t parent=cache;
    for(unsigned off=0;off<4;off+=2) {
        char part[3]={final_names[index][off],final_names[index][off+1],0};
        vnode_t v=find(parent,part);
        if(!v && make) v=add(parent,part,1000+used,DIR_NODE,0755);
        if(!v) return NULLVP;
        parent=v;
    }
    return parent;
}
static void prepare(void) {
    memset(tree,0,sizeof(tree));
    used=refs=allocated=pending=created=writes=reads=published=copies=attempts=opened=held=0;
    bound_dir=protected_file=NULLVP;
    m=(struct mount){{"hfs",4096,4194304},MNT_JOURNALED|MNT_NOATIME,4096,false};
    dev=(struct node){.mount=&m,.kind=DEV_NODE,.id=21};
    active=true;
    budget=240000;
    state=NX_UFS_ADMITTED|NX_UFS_HFSX|NX_UFS_SHADOW|NX_UFS_WRITE_SEEN;
    root=add(NULLVP,"root",2,DIR_NODE,0755);
    root->root=true;root->refs=1;
    cache=root;
    for(unsigned i=0;i<5;i++) cache=add(cache,path[i],ids[i],DIR_NODE,i<3?0711:0755);
    untouched=add(cache,"existing-index",9010,FILE_NODE,0600);
    entry(untouched)->length=sizeof(original);
    memcpy(entry(untouched)->bytes,original,sizeof(original));
    if(IS("physical")) state=NX_UFS_ADMITTED|NX_UFS_HFSX|NX_UFS_PHYSICAL;
    if(IS("mixed")) state|=NX_UFS_PHYSICAL;
    if(IS("fault")) state|=NX_UFS_TRANSFER_ERROR;
    if(IS("draining")) state|=NX_UFS_DRAIN_DONE;
    if(IS("missing-hfsx")) state&=~NX_UFS_HFSX;
    if(IS("unadmitted")) state&=~NX_UFS_ADMITTED;
    if(IS("inactive")) active=false;
    if(IS("full")) budget=0;
    if(IS("readonly")) m.ro=true;
    if(IS("no-journal")) m.flags&=~MNT_JOURNALED;
    if(IS("atime")) m.flags&=~MNT_NOATIME;
    if(IS("wrong-fs")) m.fs.f_fstypename="apfs";
    if(IS("wrong-size")) m.fs.f_bsize=512;
    if(IS("wrong-volume")) m.fs.f_blocks=786432;
    if(IS("wrong-device")) ++dev.id;
    if(IS("wrong-root")) root->root=false;
    if(IS("wrong-name")) strcpy(entry(cache)->name,"air-v2");
    if(IS("wrong-id")) ++tree[2].node.id;
    if(IS("wrong-parent")) ++cache->parent;
    if(IS("symlink")) tree[3].node.kind=SYMLINK_NODE;
    if(IS("not-directory")) tree[4].node.kind=FILE_NODE;
    if(IS("foreign")) tree[2].node.mount=&foreign;
    if(IS("covered")) tree[4].node.covered=true;
    if(IS("unsafe-mode")) entry(cache)->mode=0777;
    if(IS("setuid")) entry(cache)->mode=04755;
    if(IS("unsearchable")) entry(cache)->mode=0644;
    if(IS("existing")) protect(leaf(0,true),final_names[0]);
    if(IS("second-exists")) protect(leaf(1,true),final_names[1]);
    if(IS("temp-exists")) protect(leaf(0,true),TEMP);
    if(IS("unsafe-subdir")) entry(leaf(0,true))->mode=0700;
    if(IS("preexisting-dirs")) {
        for(unsigned i=0;i<3;i++) (void)leaf(i,true);
    }
}
static void verify(void) {
    assert(!opened && !held && !pending && !refs && !allocated && root->refs==1 && !dev.refs);
    for(unsigned i=1;i<used;i++) assert(!tree[i].node.refs);
    assert(find(cache,"existing-index")==untouched && entry(untouched)->length==sizeof(original));
    assert(!memcmp(entry(untouched)->bytes,original,sizeof(original)));
    if(protected_file) {
        struct entry *e=entry(protected_file);
        assert(find(e->parent,protected_name)==protected_file && protected_file->id==protected_id);
        assert(e->length==sizeof(original) && !memcmp(e->bytes,original,sizeof(original)));
    }
    for(unsigned i=0;i<3;i++) {
        vnode_t dir=leaf(i,false), file=dir?find(dir,final_names[i]):NULLVP;
        if(i>=published) {
            assert(!file || file==protected_file);
            continue;
        }
        assert(file && file!=protected_file && vnode_isreg(file));
        struct entry *e=entry(file);
        const struct nx_air_seed *s=&nx_air_seeds[i];
        assert(e->mode==0644 && e->length==s->length && !memcmp(e->bytes,nx_air_seed_data+s->offset,s->length));
    }
}
static unsigned cases;
static void trial(const char *label,int expected,unsigned count,unsigned visible) {
    scenario=label;
    prepare();
    unsigned added=999;
    int error=nx_air_install(1,(uintptr_t)scratch,root,&m,&added);
    if(error!=expected || added!=count || published!=visible) {
        fprintf(stderr,"scenario %s error=%d added=%u published=%u\n",label,error,added,published);
        abort();
    }
    verify();
    if(!error) {
        assert(writes==3 && attempts==3 && reads==5 && copies==6);
        assert(created==(IS("preexisting-dirs")?3u:7u));
        for(unsigned i=0;i<3;i++) assert(!find(leaf(i,false),TEMP));
        unsigned old=created;
        assert(nx_air_install(1,(uintptr_t)scratch,root,&m,&added)==EEXIST);
        assert(!added && created==old && writes==3 && published==3 && attempts==3);
        verify();
    }
    if(IS("existing") || IS("temp-exists") || IS("create-race")) assert(!writes && !attempts);
    if(IS("short-write")) assert(writes==1 && !reads && !attempts);
    if(IS("short-read")) assert(writes==1 && reads==3 && !attempts);
    if(IS("bad-readback")) assert(writes==1 && reads==2 && !attempts);
    if(IS("before-publish") || IS("changed-temp") || IS("late-target")) assert(!attempts);
    if(IS("before-write")) assert(!writes);
    if(IS("bad-header")) assert(!created && !writes && !reads && !attempts);
    ++cases;
}

int main(int argc,char **argv) {
    assert(NX_AIR_SEED_COUNT==3);
    if(argc==2) {
        trial("bad-header",!strcmp(argv[1],"record")?EAUTH:EINVAL,0,0);
        return 0;
    }
    trial("fresh",0,3,3);
    trial("preexisting-dirs",0,3,3);
    static const struct { const char *name; int error; } failures[]={
        {"physical",EROFS}, {"mixed",EROFS}, {"unadmitted",EROFS},
        {"missing-hfsx",EROFS}, {"fault",EROFS}, {"draining",EROFS},
        {"readonly",EROFS}, {"inactive",EROFS}, {"full",EROFS}, {"grow-not-ready",EROFS},
        {"no-journal",EROFS}, {"atime",EROFS}, {"wrong-root",EROFS},
        {"wrong-fs",EXDEV}, {"wrong-volume",EXDEV}, {"wrong-size",EXDEV},
        {"no-media",EXDEV}, {"wrong-media",EXDEV}, {"no-device",EXDEV},
        {"wrong-device",EXDEV}, {"missing-devvp",ENXIO},
        {"wrong-name",ENOENT}, {"wrong-id",ESTALE}, {"wrong-parent",ESTALE},
        {"symlink",ELOOP}, {"not-directory",EINVAL}, {"foreign",EXDEV},
        {"covered",EXDEV}, {"unsafe-mode",ESTALE}, {"setuid",ESTALE},
        {"unsearchable",EACCES}, {"wrong-owner",ESTALE}, {"wrong-group",ESTALE},
        {"unsupported-id",ESTALE}, {"unsupported-mode",ESTALE}, {"link-id",ESTALE},
        {"attr-error",EIO}, {"deny-search",EACCES}, {"unsafe-subdir",EACCES},
        {"alloc-fail",ENOMEM}, {"lookup-error",EIO}, {"existing",EEXIST},
        {"temp-exists",EEXIST}, {"namei-error",EIO}, {"parent-replaced",EXDEV},
        {"readonly-race",EXDEV}, {"covered-race",EXDEV}, {"deny-mkdir",EACCES},
        {"deny-create",EACCES}, {"create-race",EEXIST}, {"create-null",EIO},
        {"create-error",EIO}, {"named-stream",EXDEV}, {"hard-link",ESTALE},
        {"file-parent",ESTALE}, {"file-mode",EACCES}, {"deny-file",EACCES},
        {"before-write",EROFS}, {"write-error",EIO}, {"short-write",EIO},
        {"read-error",EIO}, {"short-read",EIO}, {"bad-readback",EIO},
        {"before-publish",EROFS}, {"copyout",EFAULT}, {"open-denied",EACCES},
        {"bad-fd",EBADF}, {"wrong-fd",EXDEV}, {"changed-temp",ESTALE},
        {"late-target",EEXIST}, {"rename-race",EEXIST}, {"rename-error",EIO},
    };
    for(unsigned i=0;i<sizeof(failures)/sizeof(failures[0]);i++)
        trial(failures[i].name,failures[i].error,0,0);
    trial("second-exists",EEXIST,1,1);
    trial("second-short",EIO,1,1);
    // The rename may have committed before a later error. A failed
    // install does not imply rollback of already published RAM files.
    trial("rename-late",EIO,0,1);
    trial("close-error",EIO,0,1);
    trial("post-lookup-error",EIO,0,1);
    printf("PASS %u in-memory AIR install cases\n",cases);
    return 0;
}
'''


@unittest.skipUnless(widget.CC, 'a C compiler and OpenSSL are required')
class AirInstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        # The first record spans two full pages and a tail. The remaining
        # synthetic keys share both fan-out directories.
        self.blobs = [sample(1, counts=(1, 1, 1, 1, 1, 1, 2200), stage=0),
                      sample(251, stage=1), sample(157, stage=2)]
        self.assertEqual(self.blobs[1][64:66], self.blobs[2][64:66])
        self.data = header.render(self.blobs)
        self.include = self.work / header.INCLUDE
        self.include.write_bytes(self.data)

    def build(self, *args):
        source = fixture(self.blobs)
        exe = self.work / 'air-install'
        subprocess.run([widget.CC, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O2',
                        '-Wno-deprecated-declarations', *shlex.split(os.getenv('CFLAGS', '')),
                        '-UNDEBUG', *FLAGS, '-I', self.work, '-I', widget.STORAGE,
                        '-x', 'c', '-', '-lcrypto', '-o', exe], cwd=self.work,
                       input=source, text=True, check=True, timeout=60)
        return subprocess.check_output([exe, *args], cwd=self.work, timeout=30, text=True)

    def test_publish_and_faults(self):
        result = self.build()
        self.assertIn('PASS 79 in-memory AIR install cases', result)

    def test_preflight_before_any_creation(self):
        # Corrupt the last record after the independent host validator.
        # Even the first two entries must remain unpublished.
        marker = self.data.rindex(b'0x')
        broken = self.data[:marker] + b'0x00' + self.data[marker+4:]
        self.assertNotEqual(broken, self.data)
        self.include.write_bytes(broken)
        self.build('record')
        offsets = list(re.finditer(rb'\{(\d+)u, (\d+)u\}', self.data))
        self.assertEqual(len(offsets), 3)
        last = offsets[-1]
        for field, replacement in ((1, b'0'), (2, b'4294967295'), (2, b'757')):
            with self.subTest(field=field, replacement=replacement):
                self.include.write_bytes(self.data[:last.start(field)] + replacement + self.data[last.end(field):])
                self.build('table')

        # Duplicate an intact record. Both inner digests still pass, so
        # the kernel's strict key ordering must reject the set on its own.
        def payload(blob):
            return header.render([blob]).split(b'nx_air_seed_data[] = {\n', 1)[1].rsplit(b'};', 1)[0]

        second, third = map(payload, self.blobs[1:])
        self.assertEqual(len(second), len(third))
        self.assertEqual(self.data.count(third), 1)
        self.include.write_bytes(self.data.replace(third, second))
        self.build('record')

    def test_profile_guards(self):
        for flag in ('AIR_SEED', 'HFS_SHADOW', 'HFS_SHADOW_GROW', 'WIDGET_LS_SHADOW',
                     'HFS_16G', 'AIR_CAPTURE'):
            with self.subTest(flag=flag):
                macro = 'NX769J_' + flag
                options = [f'-D{macro}=1'] if flag in ('HFS_16G', 'AIR_CAPTURE') else [f'-U{macro}']
                result = subprocess.run([widget.CC, '-E', '-x', 'c', *FLAGS, *options,
                                         '-I', self.work, '-I', widget.STORAGE, '-'],
                                        input=INSTALL.read_bytes(), cwd=self.work, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.PIPE, timeout=15)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b'isolated grown shadow', result.stderr)


if __name__ == '__main__':
    unittest.main()
