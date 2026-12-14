"""Host checks for the RAM24 D94AP runtime. Never mount or touch a real volume."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches/xnu-12377/nx769j-ios27-runtime.patch'
RAM24 = ROOT / 'out/ios27/ram24/kern_exec.c'
CC = shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
FLAGS = ('XNU_NATIVE_RAM_BLOCK', 'XNU_OWNER_CACHE_MOUNT', 'XNU_OWNER_UNION_SYSTEMOS')


def additions():
    return '\n'.join(line[1:] for line in PATCH.read_text(encoding='utf-8').splitlines()
                     if line.startswith('+') and not line.startswith('+++'))


class RuntimePatchTest(unittest.TestCase):
    @unittest.skipUnless(RAM24.is_file(), 'requires the applied RAM24 kern_exec.c fixture')
    def test_real_ram24_apply_and_reverse(self):
        original = RAM24.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            # A temp directory can itself be below a Git checkout. Isolate it
            # so git apply cannot silently skip out-of-prefix paths.
            env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}

            def git(*args):
                subprocess.run(['git', '-c', 'core.autocrlf=false', *args],
                               cwd=tmp, env=env, check=True)

            git('init', '-q')
            source = Path(tmp) / 'bsd/kern/kern_exec.c'
            source.parent.mkdir(parents=True)
            source.write_bytes(original)
            git('apply', '--check', '--whitespace=error', PATCH)
            git('apply', PATCH)
            applied = source.read_text(encoding='utf-8')
            order = [
                'native_owner_data_prepare(proc_t p, user_addr_t scratch)',
                'desktop = size == (1ULL << 30)', '8B08A137-2902-40D5-8DC1-44B8F570ABB8',
                'nx769j_desktop_arg("nx769j-ufs-ro", 1)', 'nx769j_desktop_arg("nx769j-root", 1)',
                'nx769j_desktop_arg("data-persist", 0)', 'nx769j_desktop_arg("sheng-data-persist", 0)',
                'nx769j_apps_mount(p, scratch);', 'error = mount(p, &request, &result);',
                'actual != device || (vfs_flags(data_mount) & MNT_RDONLY)',
                'strcmp(vfs_statfs(data_mount)->f_fstypename, "apfs")',
                'if (!error && desktop) {', 'nx769j_ram_class_d_enable(data_mount);',
                'nx769j_d94_runtime(p, scratch, data_root, data_mount);',
                'if (!error) native_gpu_addon_prepare(p, scratch);',
                'if (!error) native_staged_apps_prepare(p, scratch, data_mount);',
                'int cache_error = native_owner_cache_prepare(', 'int data_error = native_owner_data_prepare(',
                'load_init_program_at_path(p,',
            ]
            start = 0
            for anchor in order:
                start = applied.index(anchor, start) + len(anchor)
            self.assertEqual(applied.count('nx769j_d94_runtime('), 2)
            self.assertEqual(applied[:applied.index('#define NX769J_D94_RUNTIME')].count(
                'native_cryptex_os_view(p, scratch);'), 1)
            git('apply', '--reverse', PATCH)
            self.assertEqual(source.read_bytes(), original)
        self.assertEqual(RAM24.read_bytes(), original)

    def test_no_legacy_writes_or_extra_files(self):
        text = PATCH.read_text(encoding='utf-8')
        self.assertEqual([s for s in text.splitlines() if s.startswith('diff --git ')],
                         ['diff --git a/bsd/kern/kern_exec.c b/bsd/kern/kern_exec.c'])
        self.assertFalse(any(s.startswith('-') and not s.startswith('--- ') for s in text.splitlines()))
        for name in ('native_gpu_addon_', 'native_gestalt_cache_drop', 'native_ls_store_drop',
                     'ls-store-rebuilt', 'unlink(', 'unlink1(', 'O_CREAT', 'O_TRUNC', 'FWRITE',
                     'native_cryptex_os_view(', '5C583048-'):
            self.assertNotIn(name, additions())

    @unittest.skipUnless(CC, 'requires a host C compiler')
    def test_other_builds_exclude_helpers_and_hook(self):
        for disabled in FLAGS:
            with self.subTest(disabled=disabled):
                cmd = [CC, '-E', '-P', '-x', 'c', '-']
                cmd.extend(f'-D{flag}=1' for flag in FLAGS if flag != disabled)
                result = subprocess.run(cmd, input=additions(), text=True, capture_output=True, check=True)
                self.assertFalse(result.stdout.strip())


# Compile the actual added C. Model only the VFS operations, with separate
# vnodes for the trusted OS, the union's upper layer, RAM and foreign mounts.
VFS = r'''
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#ifndef ESTALE
#define ESTALE 116
#endif
#ifndef ELOOP
#define ELOOP 40
#endif
#define XNU_OWNER_ROOT_VOLUME_UUID "E3F4AED0-4454-4D5B-833C-E27E99C4F67B"
#define XNU_OWNER_CACHE_VOLUME_UUID "8B599D21-9ABD-4050-8BA2-C61349890BED"
#define NULLVP NULL
#define NODEV (-1)
#define CAST_USER_ADDR_T(ptr) ((uintptr_t)(ptr))
#define kalloc_data(size, flags) (no_alloc ? NULL : calloc(1, size))
#define kfree_data(ptr, size) free(ptr)
#define VATTR_INIT(v) memset((v), 0, sizeof(*(v)))
#define VATTR_SET(v, field, val) ((v)->field = (val))
#define VATTR_WANTED(v, field) ((void)0)
#define VATTR_IS_SUPPORTED(v, field) (!unsupported)
#define vfs_context_current() 0
#define vfs_context_ucred(ctx) (ctx)
#define vnode_mount(v) ((v)->fs)
#define vnode_isvroot(v) ((v)->root)
#define vnode_isdir(v) ((v)->kind == VDIR)
#define vnode_isreg(v) ((v)->kind == VREG)
#define vnode_mountedhere(v) ((v)->cover)
#define vfs_statfs(fs) (fs)
#define vfs_flags(fs) ((fs)->flags)
#define vfs_isrdonly(fs) (vfs_flags(fs) & MNT_RDONLY)
#define VNOP_OPEN(dir,flags,ctx) (++opened, 0)
#define VNOP_CLOSE(dir,flags,ctx) (--opened, 0)
#define uio_offset(u) ((u)->offset)
#define uio_resid(u) ((u)->resid)
#define uio_free(u) free(u)
#define nameidone(nd) ((void)0)
#define NDINIT(nd,op,pop,fl,seg,path,ctx) (*(nd)=(struct nameidata){.ni_cnd={ (const char *)(path) },.flags=(fl)})
typedef int vfs_context_t, proc_t;
typedef uintptr_t user_addr_t;
typedef struct node *vnode_t;
typedef struct fs { int flags; vnode_t mnt_vnodecovered; const char *f_fstypename, *f_mntfromname, *f_mntonname; } *mount_t;
struct node {
    const char *name;
    vnode_t parent;
    mount_t fs, cover;
    int kind, root, refs, links, saved;
    uint64_t ino;
};
struct componentname { const char *name; };
struct nameidata { struct componentname ni_cnd; vnode_t ni_dvp, ni_vp; int flags, ni_flag; };
struct vnode_attr { int va_type, va_mode, va_nlink; uint64_t va_fileid; };
struct renameatx_np_args { user_addr_t from, to; int fromfd, tofd, flags; };
struct direntry { uint64_t d_ino, d_seekoff; uint16_t d_reclen, d_namlen; uint8_t d_type; char d_name[1024]; };
typedef struct io { unsigned char *buf; size_t resid; off_t offset; } *uio_t;
enum { VDIR, VREG, VLNK, VNODE_READDIR_EXTENDED, UIO_SYSSPACE, UIO_READ, AUTH_OPEN_NOAUTHFD };
enum { VNODE_LOOKUP_NOFOLLOW_ANY=1, VNODE_LOOKUP_NOCROSSMOUNT=2, MNT_RDONLY=1, MNT_UNION=2,
       USEDVP=1, LOCKPARENT=2, NOCROSSMOUNT=4, WILLBEDIR=8, NAMEI_NOFOLLOW_ANY=1, NAMEI_RESOLVE_BENEATH=2,
       RENAME_EXCL=1, RENAME_NOFOLLOW_ANY=2, RENAME_RESOLVE_BENEATH=4,
       O_RDONLY=0, O_DIRECTORY=1, O_NOFOLLOW_ANY=2, O_CLOEXEC=4 };
static int native_owner_cache_status, native_owner_cache_authorized=1, native_owner_cache_readonly=1,
    native_owner_cache_native_union=1, native_owner_cache_root_recheck=1,
    native_owner_cache_selected_device=4, native_owner_cache_mounted_device=4,
    native_cryptex_os_stage, native_cryptex_os_status, native_ls_store_status;
static uintptr_t native_owner_cache_current_root;
static struct fs ram={.f_fstypename="apfs"}, os={.flags=1,.f_fstypename="apfs"}, upper={.flags=3,.f_fstypename="apfs"},
    overlay={3,NULL,"bindfs","/private/var/ngpu/preboot","/private/preboot"},
    child={1,NULL,"bindfs","/System","/private/preboot/Cryptexes/OS/System"},
    apps={3,NULL,"bindfs","/private/var/staged_system_apps","/Applications"}, foreign={.f_fstypename="other"};
static struct node nodes[256];
static vnode_t rootvnode, data, appdir, point, system_dir, usr, web, os_view, extension, sys_target, usr_target, opened_fd;
static int nnode, existing, conflict, bad_target, fail_bind, mounts, creates, renames, opened,
    app_err, read_err, bad_fd, fd_holds, unsupported, cap, no_alloc, stale, cpu=1, gpu, staged=1, probes, no_source, no_public;
static unsigned char page[4096];
static vnode_t add(vnode_t parent, const char *name, mount_t fs, int kind) {
    assert(nnode < 256);
    vnode_t v = &nodes[nnode++];
    *v = (struct node){.name=name, .parent=parent, .fs=fs, .kind=kind, .links=1, .ino=(uint64_t)nnode};
    return v;
}
static vnode_t find(vnode_t parent, const char *name) {
    for (int i=0; i<nnode; ++i) if (nodes[i].parent==parent && !nodes[i].saved && !strcmp(nodes[i].name,name)) return &nodes[i];
    return NULL;
}
static int hold(vnode_t v, vnode_t *out) {
    if (!v) return ENOENT;
    v->refs++; *out=v; return 0;
}
static void vnode_put(vnode_t v) { assert(v && v->refs > 0); --v->refs; }
static int vnode_lookupat(const char *name, int flags, vnode_t *out, int ctx, vnode_t parent) {
    assert(!ctx && flags==3 && parent->fs==&ram && *name && !strchr(name,'/'));
    vnode_t v=find(parent,name);
    return v && v->kind==VLNK ? ELOOP : hold(v,out);
}
static int vnode_getattr(vnode_t v, struct vnode_attr *a, int ctx) {
    assert(!ctx); a->va_nlink=v->links; a->va_fileid=v->ino+stale; return 0;
}
static int namei(struct nameidata *nd) {
    assert(nd->flags==15 && nd->ni_flag==3 && nd->ni_dvp->fs==&ram);
    assert(!strchr(nd->ni_cnd.name,'/'));
    nd->ni_dvp->refs++;
    (void)hold(find(nd->ni_dvp, nd->ni_cnd.name), &nd->ni_vp);
    return 0;
}
static int vn_authorize_mkdir(vnode_t parent, struct componentname *c, struct vnode_attr *a, int ctx, void *unused) {
    assert(parent->fs==&ram && c->name[0] && a->va_type==VDIR && a->va_mode==0755 && !ctx && !unused);
    return 0;
}
static int vn_create(vnode_t parent, vnode_t *v, struct nameidata *nd, struct vnode_attr *a,
                     int flags, int mode, void *status, int ctx) {
    assert(nd->ni_dvp==parent && parent->fs==&ram && !flags && !mode && !status && !ctx && !*v);
    creates++; return hold(add(parent,nd->ni_cnd.name,&ram,a->va_type),v);
}
static uio_t uio_create(int n, off_t off, int seg, int rw) {
    assert(n==1 && seg==UIO_SYSSPACE && rw==UIO_READ);
    uio_t u=calloc(1,sizeof(*u)); u->offset=off; return u;
}
static int uio_addiov(uio_t u, user_addr_t base, size_t size) { u->buf=(void *)base; u->resid=size; return 0; }
static int vnode_readdir64(vnode_t v, uio_t u, int flags, int *eof, int *count, int ctx) {
    assert(opened==1 && v->fs==&ram && flags==VNODE_READDIR_EXTENDED && !ctx);
    if (read_err==1) return EIO;
    if (read_err==2) return 0;
    if (read_err==3) { u->resid++; return 0; }
    unsigned char *pos=u->buf;
    for (int i=(int)u->offset; i<nnode; i++) {
        vnode_t entry=&nodes[i]; if (entry->parent!=v || entry->saved) continue;
        const size_t n=strlen(entry->name), len=(offsetof(struct direntry,d_name)+n+8)&~(size_t)7;
        if (len>u->resid) return 0;
        struct direntry *d=(void *)pos;
        d->d_ino=entry->ino; d->d_reclen=(uint16_t)len; d->d_namlen=(uint16_t)n;
        memcpy(d->d_name,entry->name,n+1);
        if (read_err==4) d->d_reclen=0;
        if (read_err==5) d->d_name[n]='!';
        if (read_err==6) d->d_namlen=1024;
        if (read_err==7) d->d_reclen--;
        if (read_err==8) d->d_name[1]=0;
        u->offset=i+1; u->resid-=len; pos+=len;
        if (++*count==cap) return 0;
    }
    *eof=1; return 0;
}
static int copyout(const void *src, user_addr_t addr, size_t n) {
    assert(addr>=(uintptr_t)page+0xc00 && addr+n<=(uintptr_t)page+sizeof(page));
    memcpy((void *)addr,src,n); return 0;
}
static int open1(int ctx, struct nameidata *nd, int flags, struct vnode_attr *va, void *a, void *b, int *fd, int auth) {
    assert(!ctx && flags==7 && !a && !b && va && auth==AUTH_OPEN_NOAUTHFD);
    assert(!opened_fd && !opened && nd->flags==5 && !strcmp(nd->ni_cnd.name,"."));
    opened_fd=nd->ni_dvp; *fd=42; return 0;
}
static int file_vnode(int fd, vnode_t *v) {
    assert(fd==42 && !fd_holds && opened_fd);
    ++fd_holds; *v=bad_fd ? point : opened_fd; return 0;
}
static void file_drop(int fd) { assert(fd==42 && fd_holds==1); --fd_holds; }
static int renameatx_np(proc_t p, struct renameatx_np_args *r, int *res) {
    assert(p==1 && !*res && r->fromfd==42 && r->tofd==42 && r->flags==7);
    assert(opened_fd->fs==&ram && !strcmp(opened_fd->name,"Caches"));
    const char *from=(const char *)r->from, *to=(const char *)r->to;
    assert(!strchr(from,'/') && !strncmp(to,".nx769j-",8) && !strcmp(to+8,from));
    vnode_t v=find(opened_fd,from);
    assert(v && v->fs==&ram && v->kind==VREG && v->links==1);
    if (find(opened_fd,to)) return EEXIST;
    v->saved=1; renames++; return 0;
}
static int close_nocancel(proc_t p, int cred, int fd) {
    assert(p==1 && !cred && fd==42 && opened_fd && !fd_holds); opened_fd=NULL; return 0;
}
static bool nx769j_desktop_arg(const char *arg, int wanted) {
    return (!strcmp(arg,"offline-legacy-cpu-present") ? cpu : !strcmp(arg,"gpu-addon") ? gpu :
            !strcmp(arg,"owner-staged-apps") ? staged : -1)==wanted;
}
static int nx769j_app_check(const char *path, bool id, bool dir) {
    assert(!dir);
    if (!strcmp(path,"/Applications/Preferences.app/Info.plist")) { assert(!id); return 0; }
    assert(!strcmp(path,"/Applications/Weather.app/Info.plist") && id); return app_err;
}
#define EXT "/System/Library/ExtensionKit/Extensions/WebContentExtension.appex/Info.plist"
#define VIEW "/System/Cryptexes/OS"
#define PRE "/private/preboot/Cryptexes/OS"
static int vnode_lookup(const char *path, int flags, vnode_t *out, int ctx) {
    assert(!ctx); probes++;
    if (!strcmp(path,VIEW)) return hold(existing || point->cover ? os_view : NULL,out);
    if (!strcmp(path,VIEW EXT)) return hold(existing || sys_target->cover ? extension : NULL,out);
    if (!strcmp(path,EXT)) return hold(no_source || (!flags && no_public) ? NULL : web,out);
    assert(flags==VNODE_LOOKUP_NOFOLLOW_ANY);
    if (!strcmp(path,"/Applications")) return hold(appdir,out);
    if (!strcmp(path,"/System")) return hold(system_dir,out);
    if (!strcmp(path,"/usr")) return hold(usr,out);
    if (!strcmp(path,"/private/preboot")) return hold(point,out);
    if (!strcmp(path,"/private/preboot/Cryptexes")) return hold(conflict ? point : NULL,out);
    if (!strcmp(path,"/private/var/ngpu/preboot")) return hold(find(find(data,"ngpu"),"preboot"),out);
    if (!strcmp(path,PRE "/System")) return hold(sys_target,out);
    if (!strcmp(path,PRE "/usr")) return hold(bad_target ? usr : usr_target,out);
    assert(0); return EINVAL;
}
static int native_cryptex_os_bind(proc_t p, user_addr_t addr, const char *source, const char *dest, int flags) {
    assert(p==1 && addr==(uintptr_t)page && mounts<3);
    const char *sources[]={"/private/var/ngpu/preboot","/System","/usr"};
    const char *targets[]={"/private/preboot",PRE "/System",PRE "/usr"};
    vnode_t points[]={point,sys_target,usr_target};
    assert(!strcmp(source,sources[mounts]) && !strcmp(dest,targets[mounts]));
    assert(flags==(mounts ? 0 : MNT_UNION) && !points[mounts]->cover);
    if (++mounts==fail_bind) return EIO;
    points[mounts-1]->cover=mounts==1 ? &overlay : &child;
    return 0;
}
'''

CASES = r'''
#define UUID "B8795A18-1417-43CB-9fa4-AAE4ED461C65"
#define STORE "com.apple.LaunchServices-5019-v2.csstore"
#define RUN() nx769j_d94_runtime(1,(uintptr_t)page,data,&ram)
static vnode_t dir(vnode_t parent, const char *name) {
    vnode_t v=find(parent,name); return v ? v : add(parent,name,&ram,VDIR);
}
static vnode_t caches(int index) {
    vnode_t c=index==0 ? dir(dir(data,"mobile"),"Containers") : dir(data,"containers");
    vnode_t root=dir(dir(c,"Data"),index==2 ? "System" : "InternalDaemon");
    return dir(dir(dir(root,UUID),"Library"),"Caches");
}
static void gates(void) {
    cpu=0; RUN(); cpu=1; gpu=1; RUN(); gpu=0; staged=0; RUN(); staged=1;
    ram.flags=1; RUN(); ram.flags=0; data->root=0; RUN(); data->root=1;
    native_owner_cache_authorized=0; RUN(); native_owner_cache_authorized=1;
    native_owner_cache_mounted_device=6; RUN(); native_owner_cache_mounted_device=4;
    native_owner_cache_native_union=0; RUN(); native_owner_cache_native_union=1;
    native_owner_cache_current_root=0; RUN(); assert(!probes && !creates && !mounts);
}
int main(int argc, char **argv) {
    assert(argc==2);
    const char *scenario=argv[1];
    rootvnode=add(NULL,"root",&upper,VDIR);
    upper.mnt_vnodecovered=add(NULL,"oldroot",&os,VDIR);
    native_owner_cache_current_root=(uintptr_t)rootvnode;
    data=add(NULL,"var",&ram,VDIR); data->root=1;
    appdir=add(NULL,"apps",&apps,VDIR); appdir->root=1;
    point=add(NULL,"preboot",&os,VDIR);
    system_dir=add(NULL,"System",&upper,VDIR); usr=add(NULL,"usr",&upper,VDIR);
    web=add(NULL,"web",&upper,VREG); os_view=add(NULL,"view",&overlay,VDIR);
    extension=add(NULL,"ext",&child,VREG);
    sys_target=add(NULL,"sys",&overlay,VDIR); usr_target=add(NULL,"usrt",&overlay,VDIR);
    if (!strcmp(scenario,"guards")) { gates(); return 0; }
    if (!strcmp(scenario,"names")) {
        assert(nx769j_container_name(UUID) && !nx769j_container_name("..") && !nx769j_container_name("/" UUID));
        assert(!nx769j_container_name("B8795A18_1417-43CB-9fa4-AAE4ED461C65"));
        assert(!nx769j_container_name("B8795A18-1417-43CB-9fa4-AAE4ED461C6X"));
        assert(nx769j_ls_store_name(STORE) && !nx769j_ls_store_name(STORE ".bak"));
        assert(!nx769j_ls_store_name("com.apple.LaunchServices-0-v2.csstore"));
        assert(!nx769j_ls_store_name("com.apple.LaunchServices-12345678901-v2.csstore"));
        assert(!nx769j_ls_store_name("com.apple.LaunchServices-5019-v3.csstore"));
        assert(!nx769j_ls_store_name("com.apple.LaunchServices-../foo-v2.csstore"));
        vnode_t out=NULL;
        assert(nx769j_ram_child(data,"..",true,&out)==EINVAL);
        assert(nx769j_ram_child(data,"/private/var",true,&out)==EINVAL);
        return 0;
    }
    int expected_mounts=0, expected_dirs=0, expected_moves=0;
    existing=1;
    if (!strcmp(scenario,"fresh")) {
        existing=0; expected_mounts=3; expected_dirs=6;
    } else if (!strcmp(scenario,"present")) {
        (void)caches(1);
    } else if (!strcmp(scenario,"all")) {
        cap=1;
        for (int i=0; i<3; i++) {
            vnode_t c=caches(i);
            add(c,"unrelated",&ram,VREG); add(c,STORE ".bak",&ram,VREG);
            add(c,STORE,&ram,VREG);
        }
        expected_moves=3;
    } else if (!strcmp(scenario,"wrong-fd")) {
        bad_fd=1; add(caches(0),STORE,&ram,VREG);
    } else if (!strcmp(scenario,"collision")) {
        vnode_t c=caches(0); add(c,STORE,&ram,VREG); add(c,".nx769j-" STORE,&ram,VREG);
    } else if (!strcmp(scenario,"unsafe")) {
        add(caches(0),STORE,&ram,VLNK);
        add(caches(1),STORE,&ram,VDIR);
        add(caches(2),STORE,&foreign,VREG);
    } else if (!strcmp(scenario,"links")) {
        add(caches(1),STORE,&ram,VREG)->links=2;
    } else if (!strcmp(scenario,"stale") || !strcmp(scenario,"unsupported")) {
        stale=!strcmp(scenario,"stale"); unsupported=!stale;
        add(caches(1),STORE,&ram,VREG);
    } else if (!strcmp(scenario,"parents")) {
        add(caches(0),STORE,&ram,VREG); dir(data,"mobile")->kind=VLNK;
        add(caches(1),STORE,&ram,VREG); caches(1)->parent->cover=&foreign;
        add(caches(2),STORE,&ram,VREG); caches(2)->fs=&foreign;
    } else if (!strcmp(scenario,"limit")) {
        static char labels[9][64];
        for (unsigned i=0; i<9; i++) {
            snprintf(labels[i],64,"com.apple.LaunchServices-%u-v2.csstore",100+i);
            add(caches(0),labels[i],&ram,VREG);
        }
    } else if (!strncmp(scenario,"read",4)) {
        add(caches(0),STORE,&ram,VREG); read_err=atoi(scenario+4);
    } else if (!strcmp(scenario,"oom")) {
        no_alloc=1;
    } else if (!strcmp(scenario,"apps")) {
        app_err=ENOENT; add(caches(1),STORE,&ram,VREG);
    } else if (!strcmp(scenario,"wrong-apps")) {
        apps.f_mntfromname="/private/var/other"; add(caches(1),STORE,&ram,VREG);
    } else if (!strcmp(scenario,"wrong-view")) {
        child.f_mntfromname="/other"; add(caches(1),STORE,&ram,VREG);
    } else if (!strcmp(scenario,"public")) {
        no_public=1; add(caches(1),STORE,&ram,VREG);
    } else if (!strcmp(scenario,"partial")) {
        extension->kind=VDIR; add(caches(1),STORE,&ram,VREG);
    } else {
        existing=0;
        add(caches(2),STORE,&ram,VREG);
        if (!strcmp(scenario,"foreign")) point->fs=&foreign;
        else if (!strcmp(scenario,"covered")) point->root=1;
        else if (!strcmp(scenario,"occupied")) conflict=1;
        else if (!strcmp(scenario,"source")) usr->fs=&foreign;
        else if (!strcmp(scenario,"missing")) no_source=1;
        else if (!strcmp(scenario,"symlink")) add(data,"ngpu",&ram,VLNK);
        else if (!strcmp(scenario,"reuse")) dir(dir(data,"ngpu"),"preboot");
        else if (!strcmp(scenario,"overmount")) dir(data,"ngpu")->cover=&foreign;
        else if (!strcmp(scenario,"bad-target")) { bad_target=1; expected_mounts=1; expected_dirs=6; }
        else if (!strncmp(scenario,"fail",4)) { expected_mounts=fail_bind=atoi(scenario+4); expected_dirs=6; }
        else assert(0);
    }
    RUN();
    assert(mounts==expected_mounts && creates==expected_dirs && renames==expected_moves);
    assert(!opened && !opened_fd);
    for (int i=0; i<nnode; ++i) assert(!nodes[i].refs);
    if (read_err) assert(native_ls_store_status<0);
    return 0;
}
'''


@unittest.skipUnless(CC, 'requires a host C compiler')
class RuntimeVfsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.exe = Path(tmp.name) / 'runtime.exe'
        helpers, hook = additions().split('#endif /* NX769J_D94_RUNTIME */')
        assert 'nx769j_d94_runtime(p, scratch, data_root, data_mount);' in hook
        helpers = '\n'.join(s for s in helpers.splitlines() if not s.startswith('#include'))
        source = VFS + helpers + '\n#endif\n' + CASES
        subprocess.run([CC, '-std=c11', '-Wall', '-Wextra', '-Werror',
                        *(f'-D{flag}=1' for flag in FLAGS), '-x', 'c', '-', '-o', cls.exe],
                       input=source, text=True, check=True, cwd=tmp.name)

    def run_case(self, case):
        proc = subprocess.run([self.exe, case], capture_output=True, text=True,
                              cwd=self.exe.parent, timeout=5)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc.stdout

    def test_only_verified_cpu_desktop(self):
        self.run_case('guards')

    def test_valid_uuid_store_and_leaf_names_only(self):
        self.run_case('names')

    def test_fresh_seed_installs_readonly_view_without_ls_hits(self):
        log = self.run_case('fresh')
        self.assertIn('view=0 before_ext=2 stage=5 status=0', log)
        self.assertIn('roots=0 caches=0 hits=0 ready=1 moved=0 rejected=0 errors=0 status=0', log)
        for prefix in ('', '/System/Cryptexes/OS'):
            self.assertIn(f'WebKit path={prefix}/System/Library/ExtensionKit/Extensions/'
                          'WebContentExtension.appex/Info.plist status=0', log)

    def test_existing_view_skips_all_mounts_and_counts_empty_cache(self):
        log = self.run_case('present')
        self.assertIn('view=0 before_ext=0 stage=5 status=0', log)
        self.assertIn('roots=1 caches=1 hits=0 ready=1 moved=0', log)

    def test_all_three_roots_and_pagination(self):
        log = self.run_case('all')
        self.assertIn('roots=3 caches=3 hits=3 ready=1 moved=3 rejected=3 errors=0 status=0', log)
        self.assertEqual(log.count('rename=0'), 3)

    def test_exclusive_move_reports_real_failure(self):
        for case in ('collision', 'wrong-fd'):
            with self.subTest(case=case):
                log = self.run_case(case)
                self.assertIn('hits=1 ready=1 moved=0 rejected=0 errors=1', log)
                self.assertRegex(log, r'rename=[1-9]')

    def test_no_links_mismatches_or_foreign_mounts(self):
        for case in ('unsafe', 'links', 'parents', 'stale', 'unsupported'):
            with self.subTest(case=case):
                self.assertRegex(self.run_case(case), r'hits=0 ready=1 moved=0 rejected=\d+ errors=[1-3]')

    def test_malformed_or_incomplete_scans_are_not_empty_successes(self):
        for case in ['limit', 'oom'] + [f'read{i}' for i in range(1, 9)]:
            with self.subTest(case=case):
                self.assertRegex(self.run_case(case), r'hits=0 .*moved=0 .*errors=1 status=[1-9]')

    def test_unready_views_leave_verified_hits_in_place(self):
        for case in ('apps', 'public', 'wrong-apps', 'wrong-view', 'partial', 'foreign', 'covered', 'occupied', 'source', 'missing',
                     'symlink', 'reuse', 'overmount', 'bad-target', 'fail1', 'fail2', 'fail3'):
            with self.subTest(case=case):
                log = self.run_case(case)
                self.assertIn('hits=1 ready=0 moved=0', log)
                if case not in ('apps', 'public', 'wrong-apps'):
                    self.assertRegex(log, r'Cryptex .*stage=\d+ status=[1-9]')


if __name__ == '__main__':
    unittest.main()
