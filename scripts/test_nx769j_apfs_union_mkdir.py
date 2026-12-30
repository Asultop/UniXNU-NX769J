"""Exercise the staged APFS lookup and 24A446 mkdir on a host.

Set NX769J_XNU_WORK to a prepared XNU tree to also run the kernel's union
retry and mkdir1at with its public and private componentname definitions.
All inputs are read-only. The directory records and VFS references are local.
"""
import os
from pathlib import Path
import re
import runpy
import shlex
import subprocess
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
NS = runpy.run_path(str(HERE/'test_nx769j_apfs_namespace.py'))
COLD = runpy.run_path(str(HERE/'test_nx769j_apfs_cold.py'))
section = COLD['section']
BUILD = NS['BUILD']
CC = COLD['links']['CC']
FLAG = 'NX769J_APFS_UNION_MKDIR'


HEAD = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#define dev_t int32_t
#define NODEV (-1)
#define NULLVP NULL
typedef struct vnode *vnode_t;
typedef struct mount *mount_t;
typedef void *vfs_context_t;
'''

# Minimal types for the standalone lookup tests. The XNU test substitutes
# the selected tree's declarations, flags and NDINIT.
ABI = r'''
enum { LOOKUP, CREATE, DELETE, RENAME, ISDOTDOT=0x2000, MAKEENTRY=0x4000, ISLASTCN=0x8000 };
struct componentname {
    uint32_t cn_nameiop,cn_flags;
#ifdef BSD_KERNEL_PRIVATE
    struct nameidata *cn_ndp;
#endif
    char *cn_nameptr;
    int cn_namelen;
};
#ifdef BSD_KERNEL_PRIVATE
enum { OP_OPEN=4, OP_MKDIR=20, WILLBEDIR=0x80000, NAMEI_NOUNION=0x200000,
       NAMEI_COMPOUNDMKDIR=0x40, NAMEI_TRAILINGSLASH=4 };
struct nameidata { int ni_op,ni_flag; struct componentname ni_cnd; };
#endif
enum { VROOT=1, MNT_RDONLY=1, MNT_UNION=32 };
'''

HOST = r'''
enum { VDIR=2 };
struct apfs_vol { int error,reads; };
struct apfs_mount {
    struct apfs_vol am_vol;
    unsigned am_lookup_positive_hits,am_lookup_negative_hits,am_lookup_negative;
    int am_nsynth,am_alias_apps,cache;
};
struct apfs_synth { uint64_t id; };
struct apfs_node { uint64_t an_id,an_parent; };
struct mount { unsigned mnt_flag; vnode_t mnt_vnodecovered; };
struct vnode {
    struct apfs_node node;
    struct apfs_mount fs;
    mount_t v_mount,v_mountedhere;
    const char *v_name;
    vnode_t v_parent;
    int v_flag,v_type,v_nc_generation,refs;
};
struct vnop_lookup_args { vnode_t a_dvp; struct componentname *a_cnp; vnode_t *a_vpp; };
static struct vnode upper,lower,leaf;
static struct mount top,base;
static int locked,origin_error;
static int vnode_get(vnode_t v) { ++v->refs; return 0; }
static void vnode_put(vnode_t v) { assert(v && v->refs>0); --v->refs; }
#define APFS_VP(v) (&(v)->node)
#define APFS_VP_MOUNT(v) (&(v)->fs)
#define APFS_SYNTH_BASE UINT64_C(0x0ffffffffffff000)
#define vnode_isdir(v) ((v)->v_type==VDIR)
#define os_atomic_inc(p,order) (++*(p))
#define apfs_lock(m) do { assert(!locked); locked=1; } while (0)
#define apfs_unlock(m) do { assert(locked); locked=0; } while (0)
#define apfs_note_origin(...) origin_error
static int cache_lookup(vnode_t dvp,vnode_t *vpp,struct componentname *cnp) {
    if (dvp->fs.cache>0) { *vpp=&leaf; vnode_get(&leaf); return -1; }
    if (cnp->cn_nameiop==CREATE || cnp->cn_nameiop==RENAME) dvp->fs.cache=0;
    return dvp->fs.cache<0 ? ENOENT : 0;
}
static void cache_enter(vnode_t dvp,vnode_t vp,struct componentname *cnp) {
    assert(!locked && !vp && cnp->cn_nameiop==LOOKUP);
    dvp->fs.cache=-1;
}
static int apfs_lookup(struct apfs_vol *vol,uint64_t dir,const char *name,size_t n,
                       uint64_t *id,uint8_t *dt) {
    assert(locked);
    ++vol->reads; *id=42;
    return vol->error;
}
static const struct apfs_synth *apfs_synth_find(struct apfs_mount *m,uint64_t dir,
                                                 const char *name,size_t n) {
    static const struct apfs_synth s={43};
    assert(locked);
    return &s;
}
static int apfs_node_vnode(struct apfs_mount *m,uint64_t id,vnode_t dvp,
                           struct componentname *cnp,vnode_t *out) {
    assert(!locked && (id==42 || id==43));
    *out=&leaf;
    return vnode_get(&leaf);
}
static void roots(void) {
    assert(!locked && !upper.refs && !lower.refs && !leaf.refs);
    top=(struct mount){MNT_RDONLY|MNT_UNION,&lower};
    base=(struct mount){MNT_RDONLY,NULL};
    upper=(struct vnode){.v_mount=&top,.v_flag=VROOT,.v_type=VDIR,.node.an_id=2};
    lower=(struct vnode){.v_mount=&base,.v_mountedhere=&top,.v_flag=VROOT,.v_type=VDIR,.node.an_id=2};
    upper.fs.am_vol.error=ENOENT;
    lower.fs.am_alias_apps=1;
    origin_error=0;
}
'''

OWNER = r'''
static vnode_t rootvnode;
static unsigned mounted;
static bool online;
static dev_t system_device;
#define vnode_isvroot(v) ((v)->v_flag & VROOT)
#define vnode_mount(v) ((v)->v_mount)
#define vnode_mountedhere(v) ((v)->v_mountedhere)
#define vfs_isrdonly(m) ((m)->mnt_flag & MNT_RDONLY)
#define vfs_flags(m) ((m)->mnt_flag)
dev_t nx769j_resident_device(unsigned i) {
    assert(!locked && i<2);
    return i ? system_device : 10;
}
static void reset(void) {
    roots();
    online=true;
    mounted=3;
    system_device=11;
    rootvnode=&upper;
    native_owner_cache_current_root=(uintptr_t)&upper;
    native_owner_cache_original_root=(uintptr_t)&lower;
    native_owner_cache_status=0;
    native_owner_cache_authorized=native_owner_cache_readonly=1;
    native_owner_cache_native_union=native_owner_cache_root_recheck=1;
    native_owner_cache_selected_device=native_owner_cache_mounted_device=system_device;
}
'''

OWNER_GLOBALS = r'''
volatile int native_owner_cache_status,native_owner_cache_authorized,native_owner_cache_readonly;
volatile int native_owner_cache_root_recheck,native_owner_cache_native_union;
volatile uintptr_t native_owner_cache_current_root,native_owner_cache_original_root;
volatile dev_t native_owner_cache_selected_device,native_owner_cache_mounted_device;
'''

PUBLIC = r'''
int main(void) {
    roots();
    struct componentname cn={.cn_nameiop=CREATE,.cn_flags=ISLASTCN|0x80000,
                             .cn_nameptr="private",.cn_namelen=7};
    vnode_t out=&leaf;
    struct vnop_lookup_args ap={&upper,&cn,&out};
    assert(apfs_vnop_lookup(&ap)==EROFS && !out && !locked);
}
'''

PRIVATE = r'''
static struct nameidata nd;
static struct componentname *cn=&nd.ni_cnd;
static void prepare(void) {
    reset();
    nd=(struct nameidata){.ni_op=OP_MKDIR,.ni_flag=NAMEI_COMPOUNDMKDIR};
    *cn=(struct componentname){.cn_nameiop=CREATE,.cn_flags=ISLASTCN|WILLBEDIR|MAKEENTRY,
                               .cn_nameptr="private",.cn_namelen=7,.cn_ndp=&nd};
}
static void check(vnode_t parent,int expected) {
    vnode_t out=&leaf;
    struct vnop_lookup_args ap={parent,cn,&out};
    assert(apfs_vnop_lookup(&ap)==expected && !locked);
    assert(out==(expected ? NULL : &leaf));
    if (out) vnode_put(out);
    assert(!leaf.refs && !upper.refs && !lower.refs);
    if (cn->cn_nameiop!=LOOKUP) assert(!parent->fs.am_lookup_negative);
}
#define DENY(expr) do { prepare(); expr; check(&upper,EROFS); } while (0)
int main(void) {
    prepare(); check(&upper,ENOENT);
    cn->cn_flags &= ~MAKEENTRY;
    nd.ni_flag |= NAMEI_TRAILINGSLASH;
    char component[7]={'p','r','i','v','a','t','e'};
    cn->cn_nameptr=component;
    check(&upper,ENOENT);
    DENY(cn->cn_nameptr="Private");
    DENY(cn->cn_nameptr="privatE");
    DENY(cn->cn_nameptr="private2"; cn->cn_namelen=8);
    DENY(cn->cn_namelen=6);
    DENY(cn->cn_nameptr=NULL);
    DENY(cn->cn_nameiop=RENAME);
    DENY(cn->cn_flags &= ~WILLBEDIR);
    DENY(nd.ni_op=OP_OPEN);
    DENY(nd.ni_flag |= NAMEI_NOUNION);
    DENY(cn->cn_ndp=NULL);
    struct nameidata other=nd;
    DENY(cn->cn_ndp=&other);
    DENY(rootvnode=&lower);
    DENY(upper.v_flag=0);
    DENY(native_owner_cache_current_root=0);
    DENY(native_owner_cache_original_root=1);
    DENY(native_owner_cache_status=EIO);
    DENY(native_owner_cache_authorized=0);
    DENY(native_owner_cache_readonly=0);
    DENY(native_owner_cache_root_recheck=0);
    DENY(native_owner_cache_native_union=0);
    DENY(upper.v_mount=NULL);
    DENY(top.mnt_flag &= ~MNT_RDONLY);
    DENY(top.mnt_flag &= ~MNT_UNION);
    DENY(top.mnt_vnodecovered=NULL);
    DENY(top.mnt_vnodecovered=&upper);
    DENY(lower.v_mountedhere=NULL);
    DENY(lower.v_flag=0);
    DENY(lower.v_mount=NULL);
    DENY(lower.v_mount=&top);
    DENY(base.mnt_flag &= ~MNT_RDONLY);
    DENY(base.mnt_flag |= MNT_UNION);
    DENY(native_owner_cache_selected_device=10);
    DENY(native_owner_cache_mounted_device=10);
    DENY(native_owner_cache_selected_device=native_owner_cache_mounted_device=10);
    DENY(system_device=NODEV);
    DENY(online=false);
    DENY(mounted=1);
    DENY(mounted=2);
    prepare(); lower.fs.am_vol.error=ENOENT; check(&lower,EROFS);
    prepare(); cn->cn_flags &= ~ISLASTCN; check(&upper,ENOENT);
    prepare(); cn->cn_nameiop=DELETE; check(&upper,ENOENT);
    prepare(); upper.fs.am_vol.error=EIO; check(&upper,EIO);
    prepare(); upper.fs.am_vol.error=0; check(&upper,0);
    prepare(); upper.fs.am_nsynth=1; check(&upper,0);
    prepare(); upper.fs.cache=1; check(&upper,0);
    origin_error=EIO; check(&upper,EIO);
    assert(upper.fs.am_lookup_positive_hits==2 && !upper.fs.am_vol.reads);
    prepare(); cn->cn_nameiop=LOOKUP; check(&upper,ENOENT); check(&upper,ENOENT);
    assert(upper.fs.am_lookup_negative==1 && upper.fs.am_lookup_negative_hits==1);
    prepare(); upper.fs.cache=-1; check(&upper,ENOENT);
    assert(!upper.fs.cache && upper.fs.am_vol.reads==1);
    DENY(upper.fs.cache=-1; online=false);
}
'''


def owner(globals_source=OWNER_GLOBALS):
    source = (HERE.parent/'package/storage/Nx769jResidentRoot.cpp').read_text()
    auth = section(source, 'int native_verified_block_root_authorized(dev_t dev)\n{',
                   'extern "C" int native_verified_block_volume_device')
    return globals_source + OWNER + auth


XNU = r'''
#define CONFIG_UNION_MOUNTS 1
#define vnode_compound_open_available(v) 0
#define vfs_context_is64bit(ctx) 1
#define AUDIT_ARG(...) ((void)0)
#define nameidone(ndp) ((void)0)
/* A missing read-only directory must fail before authorization or creation. */
#define vnode_compound_mkdir_available(v) (abort(),0)
#define VATTR_SET(...) ((void)batched)
#define vn_authorize_mkdir(...) (abort(),0)
#define vn_create(...) (abort(),0)
#define vnode_update_identity(...) abort()
enum { EKEEPLOOKING=-8, VNODE_UPDATE_NAME=1, VNODE_UPDATE_PARENT=2 };
struct vnode_attr { int va_mode; };
static int lower_busy,lower_denied,attempts;
static int vnode_getwithref(vnode_t v) {
    assert(v==&lower && !v->refs && !locked);
    ++attempts;
    return lower_busy ? EBUSY : vnode_get(v);
}
static int lookup_traverse_union(vnode_t vp,vnode_t *new_dvp,vfs_context_t ctx) {
    @ROOT@
    abort();
}
static int lookup_authorize_search(vnode_t dp,struct componentname *cnp,int cached,vfs_context_t ctx) {
    assert(dp->refs==1 && !cached);
    return dp==&lower && lower_denied ? EACCES : 0;
}
static int VNOP_LOOKUP(vnode_t dp,vnode_t *out,struct componentname *cnp,vfs_context_t ctx) {
    struct vnop_lookup_args ap={dp,cnp,out};
    return apfs_vnop_lookup(&ap);
}
@COMPOUND@
static int nameiat(struct nameidata *ndp,int fd) {
    vnode_t dp=rootvnode,tdp;
    int error,dp_authorized=0,nc_generation;
    struct componentname *cnp=&ndp->ni_cnd;
    vfs_context_t ctx=cnp->cn_context;
    assert(cnp->cn_ndp==ndp && !strcmp(ndp->ni_dirp,"/private"));
    cnp->cn_flags |= ISLASTCN|MAKEENTRY;
    cnp->cn_nameptr=ndp->ni_dirp+1;
    cnp->cn_namelen=7;
    ndp->ni_dvp=dp;
    vnode_get(dp);
#if CONFIG_UNION_MOUNTS
@RETRY@
        goto bad;
    }
    assert(ndp->ni_vp==&leaf && nc_generation==dp->v_nc_generation);
    return 0;
bad:
    if (dp) vnode_put(dp);
    return error;
}
@MKDIR@
static void result(int expected,int traversals,int reads) {
    attempts=0;
    struct vnode_attr attr={0};
    assert(mkdir1at(NULL,"/private",&attr,-2,UIO_USERSPACE)==expected);
    assert(attempts==traversals && lower.fs.am_vol.reads==reads);
    assert(!upper.refs && !lower.refs && !leaf.refs && !locked);
    assert(!upper.fs.am_lookup_negative && !lower.fs.am_lookup_negative);
    lower_busy=lower_denied=0;
}
int main(void) {
    reset(); upper.fs.am_vol.error=0; result(EEXIST,0,0);
    reset(); upper.fs.am_vol.error=EIO; result(EIO,0,0);
    reset(); online=false; result(EROFS,0,0);
#if NX769J_APFS_UNION_MKDIR
    reset(); result(EEXIST,1,1);
    reset(); upper.fs.cache=-1; lower.fs.cache=1; result(EEXIST,1,0);
    reset(); lower.fs.am_vol.error=ENOENT; result(EROFS,1,1);
    reset(); lower.fs.am_vol.error=EIO; result(EIO,1,1);
    reset(); lower_busy=1; result(ENOENT,1,0);
    reset(); lower_denied=1; result(EACCES,1,0);
#else
    reset(); result(EROFS,0,0);
#endif
}
'''


def xnu_sources(bsd):
    vnode = (bsd/'sys/vnode.h').read_text()
    namei = (bsd/'sys/namei.h').read_text()
    headers = namei + (bsd/'sys/vnode_internal.h').read_text() + (bsd/'sys/mount.h').read_text()
    flags = 'VROOT MNT_RDONLY MNT_UNION LOCKPARENT AUDITVNPATH1 WILLBEDIR DONOTAUTH CN_WANTSRSRCFORK'
    abi = section(vnode, 'struct componentname {', '/* The following structure specifies a vnode')
    for flag in flags.split():
        abi += re.search(r'(?m)^#define\s+' + flag + r'\s+0x[\da-fA-F]+', headers)[0] + '\n'
    abi += '''#ifdef BSD_KERNEL_PRIVATE
typedef char *user_addr_t;
enum uio_seg { UIO_USERSPACE, UIO_USERSPACE64, UIO_USERSPACE32 };
'''
    abi += section(vnode, 'enum path_operation ', '\n};') + '};\n'
    abi += section(namei, '#define PATHBUFLEN', '\n#ifdef KERNEL\n')
    abi += section(namei, '#define NDINIT(', '\n#endif /* KERNEL */') + '#endif\n'
    kern = (bsd/'kern/kern_exec.c').read_text()
    globals_source = section(kern, 'volatile int native_owner_cache_stage', 'char native_owner_cache_device_path')
    lookup = (bsd/'vfs/vfs_lookup.c').read_text()
    syscalls = (bsd/'vfs/vfs_syscalls.c').read_text()
    # Only the root case is reachable. A successful final lookup returns its
    # referenced leaf to mkdir1at. No creation or EJUSTRETURN path is allowed.
    cases = XNU.replace('@ROOT@', section(lookup, 'if (vp && vp->v_flag & VROOT)', 'path = namei_alloc('))
    cases = cases.replace('@COMPOUND@', section(lookup, 'int\nnamei_compound_available(',
                                                'int\nlookup_check_for_resolve_prefix('))
    cases = cases.replace('@RETRY@', section(lookup, 'unionlookup:', 'if (error != EJUSTRETURN)'))
    cases = cases.replace('@MKDIR@', section(syscalls, 'static int\nmkdir1at(', '/*\n * mkdir_extended:'))
    return abi, owner(globals_source), cases


class UnionMkdir(unittest.TestCase):
    def test_profile_gate(self):
        enabled = BUILD['union_mkdir_enabled']
        good = {'XNU_RESIDENT_IO': '1', NS['ALIAS']: '1', 'UNIXNU_IPSW_BUILD': '24A446'}
        self.assertTrue(enabled(good))
        for key in good:
            self.assertFalse(enabled({k: v for k, v in good.items() if k != key}))
            self.assertFalse(enabled({**good, key: '0'}))
        self.assertFalse(enabled({**good, 'UNIXNU_IPSW_BUILD': '20F66'}))
        with self.assertRaises(ValueError):
            enabled({**good, NS['ALIAS']: 'true'})

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        alias = NS['stage_pair'](COLD, cls.root)
        cls.lookups = {}
        for enabled, dest in ((False, cls.root/'staged'), (True, alias)):
            ops = (dest/'apfs_vnops.c').read_text()
            cls.lookups[enabled] = section(ops, '/* ------------------------------------------------------------------ lookup',
                                          '/* ------------------------------------------------------------------ attributes')

    def run_case(self, abi, cases, *, alias=True, flag=1, private=''):
        flags = [f'-D{NS["ALIAS"]}=1'] if alias else []
        if flag is not None:
            flags.append(f'-D{FLAG}={flag}')
        if private:
            flags.append('-DBSD_KERNEL_PRIVATE=1')
        source = HEAD + abi + HOST + private + self.lookups[alias] + cases
        exe = self.root/'union-mkdir'
        subprocess.run([CC, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-Wno-unused-parameter', *shlex.split(os.getenv('CFLAGS', '')),
                        '-UNDEBUG', *flags, '-x', 'c', '-', '-o', exe],
                       input=source, text=True, check=True, timeout=45)
        subprocess.run([exe], check=True, timeout=10)

    def test_public_abi(self):
        self.assertNotIn(FLAG, self.lookups[False])
        for alias, flag in ((False, None), (True, None), (True, 0)):
            with self.subTest(alias=alias, flag=flag):
                self.run_case(ABI, PUBLIC, alias=alias, flag=flag)

    def test_lookup(self):
        self.run_case(ABI, PRIVATE, private=owner())

    @unittest.skipUnless(os.getenv('NX769J_XNU_WORK'), 'set NX769J_XNU_WORK to a prepared XNU tree')
    def test_xnu_mkdir(self):
        abi, private, cases = xnu_sources(Path(os.environ['NX769J_XNU_WORK'])/'bsd')
        self.run_case(abi, PUBLIC, flag=0)
        self.run_case(abi, PRIVATE, private=private)
        for flag in (0, 1):
            with self.subTest(flag=flag):
                self.run_case(abi, cases, flag=flag, private=private)


if __name__ == '__main__':
    unittest.main()
