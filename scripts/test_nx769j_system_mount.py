"""Replay the 24A446 SystemOS mount and both XNU shutdown passes on a host.

Set NX769J_XNU_WORK to a prepared tree with the native union checkdirs
fix, either before or after nx769j-resident-system-mount.patch. All edits
and builds use temporary files. No filesystem is mounted.
"""
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT/'patches/xnu-12377/nx769j-resident-system-mount.patch'
EXEC = Path('bsd/kern/kern_exec.c')
CC = os.getenv('CC') or shutil.which('cc') or shutil.which('clang')


def section(text, start, end):
    pos = text.index(start)
    return text[pos:text.index(end, pos)]


def stage(tree, work):
    path = work/EXEC
    path.parent.mkdir(parents=True)
    original = (tree/EXEC).read_bytes()
    path.write_bytes(original)
    cmd = ['git', '-c', 'core.autocrlf=false', 'apply', '--whitespace=error']
    if b'vfs_setmntsystem(cache_mount);' in original:
        subprocess.run([*cmd, '--reverse', '--check', PATCH], cwd=work, check=True)
        return path.read_text()
    subprocess.run([*cmd, PATCH], cwd=work, check=True)
    edited = path.read_text()
    subprocess.run([*cmd, '--reverse', PATCH], cwd=work, check=True)
    if path.read_bytes() != original:
        raise ValueError('mount patch did not reverse cleanly')
    return edited


def source(tree, work):
    exec_src = stage(tree, work)
    syscalls = (tree/'bsd/vfs/vfs_syscalls.c').read_text()
    subr = (tree/'bsd/vfs/vfs_subr.c').read_text()
    kpi = (tree/'bsd/vfs/kpi_vfs.c').read_text()
    headers = '\n'.join((tree/'bsd/sys'/name).read_text() for name in ('mount.h', 'mount_internal.h'))
    flags = ('MNT_RDONLY MNT_UNION MNT_ASYNC MNT_ROOTFS MNT_FORCE MNTK_SYSTEM MNTK_UNMOUNT '
             'MNT_LUNMOUNT MNT_LFORCE MNT_LWAIT MNT_LMOUNT MNT_LDEAD MNT_LNOSUB '
             'VFS_ITERATE_TAIL_FIRST VFS_ITERATE_CB_DROPREF VFS_ITERATE_NOSKIP_UNMOUNT')
    definitions = []
    for name in flags.split():
        value = re.search(r'(?m)^#define\s+' + name + r'\s+(0x[0-9a-fA-F]+|\(1 << [0-9]+\))', headers)
        if not value:
            raise ValueError('unrecognized XNU flag '+name)
        definitions.append(f'#define {name} {value[1]}')
    functions = [
        section(kpi, 'void\nvfs_setmntsystem(', 'void\nvfs_setmntsystemdata('),
        section(syscalls, 'static int\ncheckdirs_callback(', '#define ROLE_ACCOUNT_UNMOUNT_ENTITLEMENT'),
        section(syscalls, 'int\ndounmount(struct mount *mp', 'void\nmount_dropcrossref('),
        section(subr, 'int\nvfs_iterate(int flags,', '/*\n * Update the vfsstatfs structure'),
        section(subr, 'struct unmount_info {', '/*\n * vfs_update_last_completion_time'),
    ]
    auth = section(exec_src, 'mount_t cache_mount = vnode_mount(mounted_root);', 'native_owner_cache_stage = 5;')
    if auth.count('vfs_setmntsystem(cache_mount);') != 1:
        raise ValueError('missing or duplicate SystemOS flag')
    return '\n'.join([*definitions, MODEL, *functions, CASES.replace('@AUTH@', auth)])


# Preserve XNU's actual mount selection, ref transfers, submount traversal,
# EBUSY retry and dounmount(). Stub lock primitives and filesystem operations.
MODEL = r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define __private_extern__
#define MAXPATHLEN 96
#define fsid_t mock_fsid
#define dev_t int
#define NODEV (-1)
#define NULLVP NULL
#define EAUTH 80
#define OSAddAtomic(a,p) (*(p)+=(a))
#define OSMemoryBarrier() ((void)0)
#define mach_absolute_time() 1
#define printf(...) ((void)0)
#define panic(...) abort()
#define strlcpy(dst,src,n) snprintf(dst,n,"%s",src)
#define kalloc_data(n,f) calloc(1,n)
#define kfree_data(p,n) free(p)
#define zalloc_flags(zone,f) calloc(1,MAXPATHLEN)
#define zfree(zone,p) release_zone(zone,p)
#define TAILQ_FOREACH(pos,head,field) for ((pos)=*(head);(pos);(pos)=(pos)->field)
#define TAILQ_NEXT(pos,field) ((pos)->field)
enum { OS, DEV, UPPER, DATA, BIND, MOUNTS };
enum { VFS_RETURNED, VFS_RETURNED_DONE, VFS_CLAIMED, VFS_CLAIMED_DONE };
enum { ZV_NAMEI=1,mount_zone,FORCECLOSE=1,SKIPSWAP=2,SKIPSYSTEM=4,SKIPROOT=8,
       VMOUNT=1,VMOUNTEDHERE=2,VFC_VFSLOCALARGS=4,FREAD=1,FWRITE=2,PROC_RETURNED=0,
       PROC_ALLPROCLIST=1,PROC_NOWAITTRANS=2,hz=100,nc_smr_enabled=0 };
typedef int boolean_t;
typedef void *vfs_context_t;
typedef struct mount *mount_t;
typedef struct vnode *vnode_t;
typedef struct { int val[2]; } fsid_t;
struct vnode {
    mount_t v_mount,v_mountedhere;
    int v_usecount,v_flag,io,locked,device;
};
struct table { int vfc_vfsflags,vfc_refcount; };
struct mount {
    mount_t mnt_list;
    struct { fsid_t f_fsid; const char *f_fstypename,*f_mntonname; } mnt_vfsstat;
    unsigned mnt_flag,mnt_kern_flag,mnt_lflag;
    vnode_t mnt_devvp,mnt_vnodecovered,mnt_realrootvp;
    struct table *mnt_vtable;
    int mnt_crossref,mnt_rwlock,locked,refs,iter;
};
struct cdirargs {vnode_t olddp,newdp;};
struct filedesc {vnode_t fd_cdir,fd_rdir;};
typedef struct proc {struct filedesc p_fd; int fd,dirs;} *proc_t;
static struct proc kernel,user;
static proc_t kernproc=&kernel;
static struct mount mounts[MOUNTS];
static struct vnode nodes[MOUNTS],device;
static struct table tables[MOUNTS];
static mount_t mountlist;
static vnode_t rootvnode;
static int vfs_unmountall_started,vfs_unmountall_finished,vfs_nummntops,mount_generation;
static int vfs_shutdown_last_completion_time,rootvnode_rw_lock;
static int pass,trace[MOUNTS],steps,busy,waits,flushed,drop_root;
static int allow=1;
static void take(int *l) {assert(!*l);*l=1;}
static void give(int *l) {assert(*l);*l=0;}
#define lck_rw_lock_exclusive take
#define lck_rw_unlock_exclusive give
#define lck_rw_done give
#define proc_fdlock(p) take(&(p)->fd)
#define proc_fdunlock(p) give(&(p)->fd)
#define proc_dirs_lock_exclusive(p) take(&(p)->dirs)
#define proc_dirs_unlock_exclusive(p) give(&(p)->dirs)
#define mount_lock(m) take(&(m)->locked)
#define mount_unlock(m) give(&(m)->locked)
#define vnode_lock_spin(v) take(&(v)->locked)
#define vnode_unlock(v) give(&(v)->locked)
#define vnode_mount(v) ((v)->v_mount)
#define vnode_mountedhere(v) ((v)->v_mountedhere)
#define vnode_specrdev(v) ((v)->device)
#define vfs_context_current() NULL
#define vfs_statfs(m) (&(m)->mnt_vfsstat)
#define vfs_flags(m) ((m)->mnt_flag)
#define native_verified_block_root_authorized(dev) (allow && (dev)==1)
static int vnode_ref(vnode_t v) {v->v_usecount++;return 0;}
static void vnode_rele(vnode_t v) {assert(v->v_usecount>0);--v->v_usecount;}
static void vnode_getalways(vnode_t v) {++v->io;}
static void vnode_put(vnode_t v) {assert(v->io>0);--v->io;}
static vnode_t vfs_devvp(mount_t m) {
    assert(m==&mounts[UPPER]);vnode_getalways(&device);return &device;
}
static int VFS_ROOT(mount_t m,vnode_t *v,void *ctx) {
    *v=m->mnt_realrootvp;vnode_getalways(*v);return 0;
}
static void proc_iterate(int flags,int (*fn)(proc_t,void *),void *arg,void *a,void *b) {
    assert(flags==(PROC_ALLPROCLIST|PROC_NOWAITTRANS));
    assert(fn(kernproc,arg)==PROC_RETURNED && fn(&user,arg)==PROC_RETURNED);
}
static void release_zone(int z,void *p) {
    if(z==ZV_NAMEI)free(p);
    else {assert(z==mount_zone && p==&mounts[OS]);++drop_root;}
}
static void mount_ref(mount_t m,int locked) {assert(!locked && !m->refs);++m->refs;}
static void mount_drop(mount_t m,int locked) {assert(m->refs==1 && m->locked==locked);--m->refs;}
static void mount_iterdrop(mount_t m) {assert(m->iter==1);m->iter=0;}
static void mount_iterdrain(mount_t m) {assert(!m->iter);m->iter=-1;}
static void mount_iterreset(mount_t m) {assert(m->iter==-1);m->iter=0;}
static void mount_refdrain(mount_t m) {assert(!m->refs && m->iter==-1 && m->locked);}
static void mount_dropcrossref(mount_t m,vnode_t vp,int need_put) {
    assert(m->mnt_crossref==1 && !vp->v_mountedhere && !need_put);--m->mnt_crossref;
}
static int mount_fillfsids(fsid_t *out,int cap) {
    int count=0;
    for(mount_t m=mountlist;m;m=m->mnt_list) {
        if(out){assert(count<cap);out[count]=m->mnt_vfsstat.f_fsid;}
        ++count;
    }
    return count;
}
static int mount_getvfscnt(void) {return mount_fillfsids(NULL,0);}
static mount_t mount_list_lookupby_fsid(fsid_t *fsid,int a,int iter) {
    for(mount_t m=mountlist;m;m=m->mnt_list)if(!memcmp(&m->mnt_vfsstat.f_fsid,fsid,sizeof *fsid)) {
        assert(!m->iter && iter==1);++m->iter;return m;
    }
    return NULL;
}
static void mount_list_remove(mount_t m) {
    mount_t *p=&mountlist;
    while(*p!=m){assert(*p);p=&(*p)->mnt_list;}
    *p=m->mnt_list;
}
static void sleep_tick(int ticks) {assert(ticks==hz && !waits);++waits;}
#define tsleep(a,b,c,t) sleep_tick(t)
static int vflush(mount_t m,vnode_t vp,int flags) {
    assert(!vp && (flags&FORCECLOSE) && (m->mnt_lflag&MNT_LFORCE));
    assert(m->mnt_rwlock && m->iter==-1 && (m->mnt_kern_flag&MNTK_UNMOUNT));
    if(m==&mounts[UPPER]) {assert(!flushed);flushed=pass;}
    return 0;
}
static int VFS_UNMOUNT(mount_t m,int flags,void *ctx) {
    assert(flags&MNT_FORCE);
    if(m==&mounts[DATA] && busy) {busy=0;return EBUSY;}
    assert(steps<MOUNTS);trace[steps++]=(int)(m-mounts);return 0;
}
#define mount_list_lock() ((void)0)
#define mount_list_unlock() ((void)0)
#define name_cache_lock() ((void)0)
#define name_cache_unlock() ((void)0)
#define cache_purgevfs(m) ((void)0)
#define IOBSDMountChange(m,k) ((void)0)
#define vfs_event_signal(a,b,c) ((void)0)
#define disk_conditioner_unmount(m) ((void)0)
#define vfs_smr_synchronize() ((void)0)
#define mount_lock_destroy(m) ((void)0)
#define wakeup(p) ((void)0)
#define vnode_getparent(v) NULL
#define vnode_isrecycled(v) 0
#define vnode_clearmountedon(v) ((void)0)
#define lock_vnode_and_post(v,k) ((void)0)
#define CLR(v,bits) ((v)&=~(bits))
#define ubc_umount(m) abort()
#define VFS_SYNC(m,a,b) 0
#define VNOP_CLOSE(v,a,b) abort()
void dounmount_submounts(mount_t,int,vfs_context_t);
'''

CASES = r'''
static struct vnode covered[MOUNTS];
static int auth(int selected) {
    vnode_t original_os_root=&nodes[OS],mounted_root=&nodes[UPPER],device_vnode;
    int error=0,cache_authorized;
    int native_owner_cache_mounted_device,native_owner_cache_readonly;
    int native_owner_cache_actual_mount_flags,native_owner_cache_native_union;
    uintptr_t native_owner_cache_current_root;
    @AUTH@
    assert(native_owner_cache_mounted_device==selected && native_owner_cache_readonly);
    assert(native_owner_cache_actual_mount_flags==(int)vfs_flags(cache_mount));
    assert(native_owner_cache_current_root==(uintptr_t)rootvnode && native_owner_cache_native_union);
done:
    assert(!device.io);
    return error;
}
static void prepare(void) {
    memset(mounts,0,sizeof mounts);memset(nodes,0,sizeof nodes);memset(covered,0,sizeof covered);
    memset(tables,0,sizeof tables);
    static const char *names[MOUNTS]={"/","/dev","/","/private/var","/alias"};
    mountlist=&mounts[OS];
    for(int i=0;i<MOUNTS;i++) {
        mount_t mp=&mounts[i];
        mp->mnt_list=i+1<MOUNTS?&mounts[i+1]:NULL;
        mp->mnt_vtable=&tables[i];tables[i].vfc_refcount=1;
        mp->mnt_vfsstat.f_fsid.val[0]=100+i;
        mp->mnt_vfsstat.f_mntonname=names[i];mp->mnt_vfsstat.f_fstypename="apfs";
        mp->mnt_realrootvp=&nodes[i];nodes[i].v_mount=mp;
        if(i==OS)continue;
        vnode_t v=i==UPPER?&nodes[OS]:&covered[i];
        v->v_mount=&mounts[i==BIND?DATA:i==DATA?UPPER:OS];
        v->v_mountedhere=mp;v->v_usecount=1;v->v_flag=VMOUNTEDHERE;
        mp->mnt_vnodecovered=v;
    }
    mounts[OS].mnt_flag=MNT_ROOTFS|MNT_RDONLY;
    mounts[DEV].mnt_kern_flag=MNTK_SYSTEM;
    mounts[UPPER].mnt_flag=MNT_UNION|MNT_RDONLY;
    mounts[DATA].mnt_vfsstat.f_fstypename="hfs";
    mounts[BIND].mnt_vfsstat.f_fstypename="bindfs";
    device.device=1;
    pass=steps=waits=flushed=drop_root=busy=0;
    mount_generation=vfs_nummntops=vfs_unmountall_started=vfs_unmountall_finished=0;
    // One ref for rootvnode and two for an ordinary process's cdir/rdir.
    // kernproc borrows rootvnode. The covering mount retains a separate ref.
    rootvnode=&nodes[OS];rootvnode->v_usecount+=3;
    kernel.p_fd.fd_cdir=rootvnode;user.p_fd.fd_cdir=user.p_fd.fd_rdir=rootvnode;
    assert(!checkdirs(rootvnode,NULL));
    assert(rootvnode==&nodes[UPPER] && kernel.p_fd.fd_cdir==rootvnode);
    assert(user.p_fd.fd_cdir==rootvnode && user.p_fd.fd_rdir==rootvnode);
    assert(nodes[OS].v_usecount==1 && nodes[UPPER].v_usecount==3 && !nodes[UPPER].io);
    assert(!kernel.fd && !kernel.dirs && !user.fd && !user.dirs && !rootvnode_rw_lock);
}
static void rejected(void) {
    prepare();
    mount_t upper=&mounts[UPPER];
    allow=0;assert(auth(1)==EAUTH);allow=1;
    assert(auth(2)==EAUTH);
    upper->mnt_flag=MNT_UNION;assert(auth(1)==EAUTH);
    upper->mnt_flag=MNT_UNION|MNT_RDONLY;
    upper->mnt_vfsstat.f_fstypename="hfs";assert(auth(1)==EAUTH);
    upper->mnt_vfsstat.f_fstypename="apfs";
#if XNU_OWNER_UNION_SYSTEMOS
    upper->mnt_flag=MNT_RDONLY;assert(auth(1)==EAUTH);
    upper->mnt_flag|=MNT_UNION;
    nodes[OS].v_mountedhere=NULL;assert(auth(1)==EAUTH);
    nodes[OS].v_mountedhere=upper;
    rootvnode=&nodes[OS];assert(auth(1)==EAUTH);
#endif
    assert(!upper->mnt_kern_flag && !upper->locked);
}
static void shutdown_case(int retry) {
    prepare();
    const int defer=NX769J_RESIDENT_IO && XNU_OWNER_UNION_SYSTEMOS;
    mount_t upper=&mounts[UPPER];
    assert(!auth(1));
    assert(upper->mnt_kern_flag==(defer?MNTK_SYSTEM:0) && !upper->locked);
    assert(upper->mnt_flag==(MNT_UNION|MNT_RDONLY));
    assert(!mounts[OS].mnt_kern_flag && !mounts[DATA].mnt_kern_flag && !mounts[BIND].mnt_kern_flag);
    assert(rootvnode==&nodes[UPPER] && nodes[OS].v_usecount==1 && nodes[UPPER].v_usecount==3);
    vnode_rele(user.p_fd.fd_cdir);vnode_rele(user.p_fd.fd_rdir);
    assert(nodes[UPPER].v_usecount==1 && !vfs_shutdown_in_progress() && !vfs_shutdown_finished());
    pass=1;busy=retry;vfs_unmountall(1);
    assert(vfs_shutdown_in_progress() && !vfs_shutdown_finished());
    assert(steps==(defer?2:3) && trace[0]==BIND && trace[1]==DATA);
    assert(flushed==(defer?0:1) && mount_getvfscnt()==(defer?3:2));
    assert(nodes[OS].v_usecount==defer && nodes[OS].v_mountedhere==(defer?upper:NULL));
    assert(!mounts[DEV].iter && !mounts[OS].iter && !drop_root);
    if(defer)assert(!upper->iter && !upper->refs && !upper->mnt_lflag && waits==retry);
    // Model the boundary after proc_shutdown(FALSE). No process exits here.
    pass=2;vfs_unmountall(0);
    assert(!vfs_shutdown_in_progress() && vfs_shutdown_finished());
    assert(flushed==(defer?2:1) && trace[2]==UPPER && trace[3]==DEV && trace[4]==OS);
    assert(!mountlist && !nodes[OS].v_usecount && !nodes[OS].v_mountedhere && drop_root==1);
    assert(steps==MOUNTS && vfs_nummntops==MOUNTS && vfs_shutdown_last_completion_time==1);
    for(int i=0;i<MOUNTS;i++) {
        mount_t m=&mounts[i];
        assert(!m->locked && !m->mnt_rwlock && !m->refs && !m->mnt_crossref);
        assert(!tables[i].vfc_refcount && (m->mnt_lflag&MNT_LDEAD));
        assert(!nodes[i].io && !nodes[i].locked && !covered[i].v_usecount && !covered[i].io);
    }
}
int main(void) {
    rejected();
    shutdown_case(0);
    if(NX769J_RESIDENT_IO && XNU_OWNER_UNION_SYSTEMOS)shutdown_case(1);
}
'''


class SystemMount(unittest.TestCase):
    def test_patch_scope(self):
        self.assertEqual((PATCH.parent/'series').read_text().splitlines().count(PATCH.name), 1)
        patch = PATCH.read_text()
        self.assertEqual(re.findall(r'(?m)^\+\+\+ b/(\S+)', patch), [EXEC.as_posix()])
        self.assertEqual(patch.count('vfs_setmntsystem(cache_mount);'), 1)
        self.assertLess(patch.index('if (!cache_authorized)'), patch.index('vfs_setmntsystem(cache_mount);'))

    @unittest.skipUnless(CC and os.getenv('NX769J_XNU_WORK'), 'set NX769J_XNU_WORK and install a host C compiler')
    def test_two_pass_vfs(self):
        tree = Path(os.environ['NX769J_XNU_WORK'])
        shutdown = (tree/'bsd/kern/kern_shutdown.c').read_text()
        offset = shutdown.index('proc_shutdown(TRUE);')
        for call in ('vfs_unmountall(TRUE);', 'proc_shutdown(FALSE);', 'vfs_unmountall(FALSE);'):
            offset = shutdown.index(call, offset)
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            code = source(tree, work)
            for resident, union in ((1, 1), (0, 1), (1, 0), (0, 0)):
                with self.subTest(resident=resident, union=union):
                    exe = work/'system-mount.exe'
                    subprocess.run([CC, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                                    '-Wno-unused-parameter', '-Wno-unused-variable', '-Wno-unused-but-set-variable',
                                    *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG',
                                    f'-DNX769J_RESIDENT_IO={resident}', f'-DXNU_OWNER_UNION_SYSTEMOS={union}',
                                    '-x', 'c', '-', '-o', exe], input=code, text=True, check=True, timeout=40)
                    subprocess.run([exe], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
