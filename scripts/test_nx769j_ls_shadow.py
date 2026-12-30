"""Exercise the shadow-only LaunchServices recovery on an in-memory VFS."""
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
INC = ROOT / 'package/storage/Nx769jLsShadow.inc'
CC = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
ENABLED = ('-DNX769J_HFS_LS_REBUILD=1', '-DNX769J_HFS_SHADOW=1')
ALIAS = '-DNX769J_APFS_APP_ALIAS=1'
SLOT = '-DNX769J_LS_R281_SLOT=1'


def runtime_helpers():
    """Use the actual path guards, name filters and bounded readdir loop."""
    text = runpy.run_path(str(ROOT / 'scripts/test_nx769j_runtime.py'))['additions']()

    def function(name):
        start = text.index('static int\n' + name + '(')
        return text[start:text.index('\n}', start) + 2]

    types = text[text.index('struct nx769j_ls_name {'):text.index('static void\nnx769j_ls_error(')]
    return '\n'.join((types, function('nx769j_ram_child'), function('nx769j_ram_dirs'),
                      function('nx769j_ls_names')))


def move_helpers():
    """Replay the actual exclusive rename and slot selection over the D94 helper."""
    text = runpy.run_path(str(ROOT / 'scripts/test_nx769j_runtime.py'))['additions']()
    for name, expected in [('session-trial', 1), ('persona-archive', 2), ('ls-slot', 1)]:
        patch = ROOT / 'patches/xnu-12377' / f'nx769j-resident-{name}.patch'
        applied = 0
        for hunk in patch.read_text(encoding='utf-8').split('\n@@ ')[1:]:
            lines = hunk.splitlines()[1:]
            if not any('int closed = close_nocancel(' in line or 'char saved[80]' in line for line in lines):
                continue
            before = '\n'.join(line[1:] for line in lines if not line.startswith('+'))
            after = '\n'.join(line[1:] for line in lines if not line.startswith('-'))
            if text.count(before) != 1:
                raise ValueError(f'Unexpected rename context in {patch.name}')
            text = text.replace(before, after)
            applied += 1
        if applied != expected:
            raise ValueError(f'Incomplete rename patch {patch.name}')
    start = text.index('static void\nnx769j_ls_error(')
    error = text[start:text.index('\n}', start) + 2]
    return error + '\n' + text[text.index('static int\nnx769j_move_exclusive('):
                               text.index('static void\nnx769j_ls_cache(')]


RECOVERY = r'''
#pragma once
static const uint64_t nx_ls_original_id = 901;
static const uint32_t nx_ls_original_size = 10080256;
static const uint8_t nx_ls_original_digest[32] = {0x82};
'''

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
#include "Nx769jLsRecovery.h"
#ifndef EAUTH
#define EAUTH EACCES
#endif
#ifndef ESTALE
#define ESTALE 116
#endif
#define STORE "com.apple.LaunchServices-33554481-v2.csstore"
#define OTHER "com.apple.LaunchServices-5019-v2.csstore"
#define SAVED ".nx769j-" STORE
#define COPY "SystemDataOnly-" STORE
#define UUID1 "00000000-0000-0000-0000-000000000001"
#define UUID2 "00000000-0000-0000-0000-000000000002"
#define IS(s) (!strcmp(scenario, (s)))
static const char *scenario;
typedef int proc_t, vfs_context_t;
typedef uintptr_t user_addr_t;
typedef char *caddr_t;
typedef struct node *vnode_t;
struct node {
    const char *name;
    vnode_t parent;
    uint64_t id;
    int refs, kind, fs, covered;
};
struct vnode_attr {
    uint64_t va_fileid, va_data_size;
    unsigned va_uid, va_gid, va_mode, va_nlink;
};
enum { DIR_NODE, REG_NODE, LINK_NODE, VNODE_READDIR_EXTENDED, UIO_SYSSPACE, UIO_READ, IO_NOAUTH };
enum { VNODE_LOOKUP_NOFOLLOW_ANY=1, VNODE_LOOKUP_NOCROSSMOUNT=2, Z_WAITOK=4, Z_ZERO=8 };
#define NULLVP NULL
#define vnode_mount(v) ((v)->fs)
#define vnode_mountedhere(v) ((v)->covered)
#define vnode_isvroot(v) (!(v)->parent)
#define vnode_isdir(v) ((v)->kind == DIR_NODE)
#define vnode_isreg(v) ((v)->kind == REG_NODE)
#define vfs_context_current() 0
#define vfs_context_ucred(ctx) (ctx)
#define vfs_context_proc(ctx) (ctx)
#define VATTR_INIT(a) memset((a),0,sizeof(*(a)))
#define VATTR_WANTED(a,f) ((void)sizeof((a)->f))
#define VATTR_IS_SUPPORTED(a,f) (!IS("unsupported-" #f))
#define VATTR_IS(a,f,val) (VATTR_IS_SUPPORTED(a,f) && (a)->f==(val))
static struct node nodes[64];
static int node_count, opened, allocated, renamed, moves, checks;
static unsigned read_bytes;
static vnode_t test_store, test_cache, later, different;
static vnode_t add(vnode_t parent, const char *name, int kind) {
    assert(node_count < 64);
    vnode_t node = &nodes[node_count++];
    *node = (struct node){name, parent, (uint64_t)node_count, 0, kind, 1, 0};
    return node;
}
static vnode_t dir(vnode_t parent, const char *name) { return add(parent, name, DIR_NODE); }
static void vnode_put(vnode_t v) { assert(v && v->refs > 0); --v->refs; }
static int vnode_lookupat(const char *name, int flags, vnode_t *out, int ctx, vnode_t parent) {
    assert(checks && !IS("physical") && !ctx && flags==3 && !strchr(name,'/') && strcmp(name,COPY));
    assert(strcmp(name,"containers") && strcmp(name,"unrelated"));
    if (renamed && IS("post-error")) return EIO;
    for (int i=0; i<node_count; i++) {
        vnode_t node = &nodes[i];
        if (node->parent!=parent || strcmp(node->name,name)) continue;
        if (node->kind==LINK_NODE) return EINVAL;
        if (renamed && IS("post-identity") && node==test_store) node=different;
        ++node->refs;
        *out=node;
        return 0;
    }
    return ENOENT;
}
static int vnode_getattr(vnode_t v, struct vnode_attr *a, int ctx) {
    assert(!ctx && v->refs && v==test_store);
    if (IS("getattr")) return EIO;
    a->va_fileid=v->id + IS("stale");
    a->va_nlink=1 + IS("link");
    a->va_uid=501 + IS("uid");
    a->va_gid=501 + IS("gid");
    /* The pinned HFS getattr returns cp->c_mode including the file type. */
    a->va_mode=0100660 | IS("mode") | (IS("setuid") ? 04000 : 0);
    a->va_data_size=nx_ls_original_size + IS("size");
    return 0;
}
static int nx769j_hfs_shadow_active(void) {
    ++checks;
    return !IS("physical") && !(IS("offline") && read_bytes);
}
static void *kalloc_data(size_t n, int flags) {
    (void)flags;
    if (IS("oom") || (allocated && IS("oom-buffer"))) return NULL;
    ++allocated;
    return calloc(1,n);
}
static void kfree_data(void *p, size_t n) {
    assert(p && n && allocated>0);
    --allocated;
    free(p);
}

/* HFS uses an opaque tag and index as the next offset, not a byte count. */
struct direntry {
    uint64_t d_ino, d_seekoff;
    uint16_t d_reclen, d_namlen;
    uint8_t d_type;
    char d_name[1024];
};
typedef struct io { unsigned char *buf; size_t resid; off_t offset; } *uio_t;
#define CAST_USER_ADDR_T(p) ((uintptr_t)(p))
#define VNOP_OPEN(v,flags,ctx) ((v)==later && IS("open-dir") ? EIO : (++opened, 0))
#define VNOP_CLOSE(v,flags,ctx) (--opened, (v)==later && IS("close-dir") ? EIO : 0)
#define uio_offset(u) ((u)->offset)
#define uio_resid(u) ((u)->resid)
#define uio_free(u) free(u)
static uio_t uio_create(int n, off_t off, int seg, int rw) {
    assert(n==1 && seg==UIO_SYSSPACE && rw==UIO_READ);
    uio_t u=calloc(1,sizeof(*u));
    u->offset=off;
    return u;
}
static int uio_addiov(uio_t u, user_addr_t buf, size_t size) {
    u->buf=(unsigned char *)buf;
    u->resid=size;
    return 0;
}
static int vnode_readdir64(vnode_t v, uio_t u, int flags, int *eof, int *entries, int ctx) {
    const int tag=1<<26;
    assert(opened==1 && v->refs && flags==VNODE_READDIR_EXTENDED && !ctx);
    if (v==later && IS("late-io")) return EIO;
    if (v==later && IS("no-progress")) return 0;
    assert(!u->offset || (u->offset & tag));
    for (int i=(int)u->offset & ~tag; i<node_count; i++) {
        vnode_t node=&nodes[i];
        if (node->parent!=v) continue;
        size_t n=strlen(node->name);
        size_t len=(offsetof(struct direntry,d_name)+n+8)&~(size_t)7;
        assert(len<=u->resid);
        struct direntry *d=(void *)u->buf;
        d->d_ino=node->id + (node==test_store && IS("dirent-id"));
        d->d_reclen=(v==later && IS("malformed")) ? 0 : (uint16_t)len;
        d->d_namlen=(uint16_t)n;
        memcpy(d->d_name,node->name,n+1);
        u->resid-=len;
        u->offset=tag | (i+1);
        *entries=1;
        return 0;
    }
    *eof=1;
    return 0;
}

/* Model the kernel digest interface. Only a complete ordered read matches. */
#define SHA256_DIGEST_LENGTH 32
typedef struct { unsigned bytes; } SHA256_CTX;
static void SHA256_Init(SHA256_CTX *c) { c->bytes=0; }
static void SHA256_Update(SHA256_CTX *c, const void *buf, unsigned n) {
    assert(n && *(const unsigned char *)buf==0x5a && c->bytes+n==read_bytes);
    c->bytes+=n;
}
static void SHA256_Final(uint8_t *out, SHA256_CTX *c) {
    memset(out,0,32);
    out[0]=c->bytes==nx_ls_original_size ? 0x82 : 0;
    if (IS("digest")) out[31]=1;
}
static int vn_rdwr(int op, vnode_t v, caddr_t buf, int n, off_t off, int space,
                   int flags, int cred, int *resid, proc_t p) {
    assert(op==UIO_READ && v==test_store && v->refs && space==UIO_SYSSPACE);
    assert(flags==IO_NOAUTH && !cred && !p && off==(off_t)read_bytes && n>0);
    assert(n<=65536 && read_bytes+(unsigned)n<=nx_ls_original_size);
    if (read_bytes && IS("io")) return EIO;
    memset(buf,0x5a,(size_t)n);
    read_bytes+=(unsigned)n;
    *resid=IS("short") && read_bytes==nx_ls_original_size;
    return 0;
}
'''

CASES = r'''
static int nx769j_ls_move(proc_t p, user_addr_t scratch, vnode_t parent,
                          const char *name, struct nx769j_ls_scan *scan) {
    assert(p==1 && scratch==0x1234 && !scan && !opened && !moves);
    assert(parent==test_cache && test_cache->refs && test_store->refs && !strcmp(name,STORE));
    assert(checks && read_bytes==nx_ls_original_size);
    ++moves;
    if (IS("collision")) return EEXIST;
    if (IS("rename")) return EIO;
    test_store->name=SAVED;
    renamed=1;
    return IS("close-file") ? EBADF : 0;
}
#include "Nx769jLsShadow.inc"

int main(int argc, char **argv) {
    assert(argc==2);
    scenario=argv[1];
    vnode_t root=dir(NULL,"var");
    vnode_t daemon=dir(dir(dir(dir(root,"mobile"),"Containers"),"Data"),"InternalDaemon");
    dir(daemon,".");
    dir(daemon,"..");
    test_cache=dir(dir(dir(daemon,UUID1),"Library"),"Caches");
    later=dir(dir(dir(daemon,UUID2),"Library"),"Caches");
    vnode_t copy=add(test_cache,COPY,REG_NODE);
    test_store=add(test_cache,IS("missing") ? "unrelated" : IS("version") ? OTHER : STORE,REG_NODE);
    test_store->id=nx_ls_original_id + IS("wrong-id");
    different=add(later,"unrelated",REG_NODE);
    add(dir(root,"containers"),STORE,REG_NODE);
    if (IS("duplicate")) add(later,STORE,REG_NODE);
    if (IS("other-store")) add(later,OTHER,REG_NODE);
    if (IS("same-cache")) add(test_cache,OTHER,REG_NODE);
    if (IS("symlink")) test_store->kind=LINK_NODE;
    if (IS("is-dir")) test_store->kind=DIR_NODE;
    if (IS("covered")) test_cache->parent->covered=1;
    if (IS("foreign")) later->fs=2;
    if (IS("limit")) {
        static char labels[9][64];
        for (unsigned i=0; i<9; ++i) {
            snprintf(labels[i],sizeof(labels[i]),"com.apple.LaunchServices-%u-v2.csstore",100+i);
            add(later,labels[i],REG_NODE);
        }
    }
    int error=nx769j_ls_shadow_rebuild(1,0x1234,root);
    assert((error==0)==IS("success"));
    if (IS("physical") || IS("offline")) assert(error==EROFS);
    if (IS("oom") || IS("oom-buffer")) assert(error==ENOMEM);
    if (IS("io") || IS("short") || IS("getattr") || IS("rename") || IS("post-error") ||
        IS("late-io") || IS("no-progress") || IS("open-dir") || IS("close-dir")) assert(error==EIO);
    if (IS("digest")) assert(error==EAUTH);
    if (IS("collision")) assert(error==EEXIST);
    if (IS("close-file")) assert(error==EBADF);
    if (IS("limit")) assert(error==E2BIG);
    int after=IS("success") || IS("post-identity") || IS("post-error") || IS("close-file");
    assert(renamed==after && moves==(after || IS("rename") || IS("collision")));
    assert(!strcmp(copy->name,COPY) && !allocated && !opened);
    for (int i=0; i<node_count; ++i) assert(!nodes[i].refs);
    return 0;
}
'''


RENAME_VFS = r'''
#define SLOT281 ".nx769j-r281-" STORE
enum { RENAME_EXCL=1, RENAME_NOFOLLOW_ANY=2, RENAME_RESOLVE_BENEATH=4,
       AUTH_OPEN_NOAUTHFD=9, O_RDONLY=1, O_DIRECTORY=2, O_NOFOLLOW_ANY=4, O_CLOEXEC=8 };
struct renameatx_np_args { user_addr_t from,to; int flags,fromfd,tofd; };
struct nameidata { vnode_t ni_dvp; };
#define NDINIT(n,...) memset(n,0,sizeof(*(n)))
#define vfs_isrdonly(m) ((m)!=1)
static char from[80], to[80];
static int fd_open, held;
static int copyout(const void *s,user_addr_t ptr,size_t len) {
    assert((ptr==0x1234+0xc00 || ptr==0x1234+0xd00) && len==strlen(s)+1 && len<=sizeof(to));
    memcpy(ptr==0x1234+0xc00 ? from : to,s,len);
    return 0;
}
static int open1(int ctx,struct nameidata *nd,int flags,struct vnode_attr *va,
                 void *a,void *b,int32_t *fd,int auth) {
    assert(!ctx && nd->ni_dvp==test_cache && !opened && !fd_open && !held);
    assert(flags==15 && va && !a && !b && auth==AUTH_OPEN_NOAUTHFD);
    fd_open=1; *fd=42; return 0;
}
static int file_vnode(int32_t fd,vnode_t *bound) {
    assert(fd_open && fd==42 && !held);
    held=1; *bound=IS("wrong-parent") ? later : test_cache;
    return 0;
}
static void file_drop(int32_t fd) { assert(fd_open && fd==42 && held); held=0; }
static int close_nocancel(proc_t p,int cred,int32_t fd) {
    assert(p==1 && !cred && fd==42 && fd_open && !held);
    fd_open=0; return IS("close-file") ? EBADF : 0;
}
static int renameatx_np(proc_t p,struct renameatx_np_args *r,int32_t *result) {
    assert(p==1 && held && fd_open && !*result && !moves);
    ++moves;
    assert(r->fromfd==42 && r->tofd==42 && r->flags==7);
    assert(r->from==0x1234+0xc00 && r->to==0x1234+0xd00);
    if (IS("other")) {
        assert(!strcmp(from,OTHER) && !strcmp(to,".nx769j-" OTHER));
        return 0;
    }
    assert(test_store->refs && test_cache->refs && checks>=2 && read_bytes==nx_ls_original_size);
    assert(!strcmp(from,STORE) && !strcmp(test_store->name,STORE));
    for (int i=0;i<node_count;i++)
        if (nodes[i].parent==test_cache && !strcmp(nodes[i].name,to)) return EEXIST;
    assert(!strcmp(to,SLOT281));
    if (IS("rename")) return EIO;
    test_store->name=to; renamed=1;
    return 0;
}
'''

SLOT_CASES = r'''
    vnode_t original=add(test_cache,SAVED,REG_NODE);
    original->id=30721;
    vnode_t occupied=IS("collision") ? add(test_cache,SLOT281,REG_NODE) : NULL;
    if (IS("other")) {
        int closed=0;
        assert(!nx769j_move_exclusive(1,0x1234,test_cache,OTHER,&closed) && !closed);
    } else {
        int error=nx769j_ls_shadow_rebuild(1,0x1234,root);
#ifdef NX769J_LS_R281_SLOT
        assert(!strcmp(nx_ls_saved,SLOT281));
        assert((error==0)==IS("success"));
        if (IS("collision")) assert(error==EEXIST && occupied && !strcmp(occupied->name,SLOT281));
        if (IS("wrong-parent")) assert(error==EXDEV && !moves);
        if (IS("physical") || IS("offline")) assert(error==EROFS && !moves);
        if (IS("digest")) assert(error==EAUTH && !moves);
        if (IS("rename")) assert(error==EIO && moves==1);
        if (IS("close-file")) assert(error==EBADF && moves==1);
        if (IS("post-identity")) assert(error==ESTALE && moves==1);
        assert(renamed==(IS("success") || IS("close-file") || IS("post-identity")));
        if (IS("success")) {
            assert(!strcmp(test_store->name,SLOT281) && test_store->id==nx_ls_original_id);
            assert(nx769j_ls_shadow_rebuild(1,0x1234,root)==ENOENT && moves==1);
        }
#else
        assert(!occupied && !strcmp(nx_ls_saved,SAVED));
        assert(error==EEXIST && moves==1 && !renamed && !strcmp(to,SAVED));
#endif
    }
    assert(original->id==30721 && original->parent==test_cache && !strcmp(original->name,SAVED));
    assert(!strcmp(copy->name,COPY) && copy->parent==test_cache);
    assert(!strcmp(test_store->name,renamed ? SLOT281 : STORE));
    assert(!allocated && !opened && !fd_open && !held);
    for (int i=0;i<node_count;i++) assert(!nodes[i].refs);
    return 0;
}
'''


@unittest.skipUnless(CC, 'requires a host C compiler')
class ShadowLaunchServices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.work = Path(tmp.name)
        cls.exe = cls.work / 'shadow.exe'
        (cls.work / INC.name).write_bytes(INC.read_bytes())
        shared = INC.with_name("Nx769jLsStore.inc")
        (cls.work / shared.name).write_bytes(shared.read_bytes())
        (cls.work / 'Nx769jLsRecovery.h').write_text(RECOVERY, encoding='utf-8')
        source = VFS + runtime_helpers() + CASES
        (cls.work / 'shadow.c').write_text(source, encoding='utf-8')
        subprocess.run([CC, '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wshadow',
                        *ENABLED, 'shadow.c', '-o', cls.exe], cwd=cls.work, check=True)

    def cases(self, *names):
        for name in names:
            with self.subTest(case=name):
                result = subprocess.run([self.exe, name], cwd=self.work, capture_output=True,
                                        text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_only_pinned_store_on_active_shadow(self):
        self.cases('success', 'physical', 'offline', 'oom', 'oom-buffer', 'missing', 'version')

    def test_finish_all_directories_before_moving(self):
        self.cases('duplicate', 'other-store', 'same-cache', 'covered', 'foreign',
                   'late-io', 'no-progress', 'open-dir', 'close-dir', 'malformed', 'limit')

    def test_identity_and_complete_read(self):
        self.cases('dirent-id', 'wrong-id', 'stale', 'getattr', 'link', 'uid',
                   'gid', 'mode', 'setuid', 'size', 'symlink', 'is-dir', 'digest', 'io', 'short')
        self.cases('unsupported-va_fileid', 'unsupported-va_nlink', 'unsupported-va_uid',
                   'unsupported-va_gid', 'unsupported-va_mode', 'unsupported-va_data_size')

    def test_move_errors_and_relookup(self):
        self.cases('collision', 'rename', 'close-file', 'post-identity', 'post-error')

    def test_r281_separate_exclusive_slot(self):
        setup = CASES[CASES.index('int main('):CASES.index('    int error=nx769j_ls_shadow_rebuild(')]
        source = VFS + runtime_helpers() + RENAME_VFS + move_helpers()
        source += '\n#include "Nx769jLsShadow.inc"\n' + setup + SLOT_CASES
        (self.work / 'slot.c').write_text(source, encoding='utf-8')
        for flags, names in [
                (ENABLED, ['default', 'other']),
                ((*ENABLED, ALIAS), ['default', 'other']),
                ((*ENABLED, ALIAS, SLOT), ['success', 'collision', 'other', 'wrong-parent',
                                           'physical', 'offline', 'digest', 'rename', 'close-file', 'post-identity'])]:
            with self.subTest(flags=flags):
                binary = self.work / 'slot.exe'
                subprocess.run([CC, '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wshadow',
                                *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG', *flags,
                                'slot.c', '-o', binary], cwd=self.work, check=True)
                for name in names:
                    with self.subTest(case=name):
                        subprocess.run([binary, name], cwd=self.work, check=True, timeout=10)

    def test_r281_both_guards_require_dedicated_build(self):
        (self.work / 'move.c').write_text(move_helpers(), encoding='utf-8')
        required = (*ENABLED, ALIAS)
        invalid = [(*required, SLOT.replace('=1', '=0'))]
        for flag in required:
            rest = tuple(x for x in required if x != flag)
            invalid += [(*rest, SLOT), (*rest, flag.replace('=1', '=0'), SLOT)]
        for unit in ('move.c', 'Nx769jLsStore.inc'):
            for flags in [(*required, SLOT), *invalid]:
                with self.subTest(unit=unit, flags=flags):
                    result = subprocess.run([CC, '-E', '-x', 'c', *flags, unit],
                                            cwd=self.work, capture_output=True)
                    self.assertEqual(result.returncode == 0, flags == (*required, SLOT))
                    if result.returncode:
                        self.assertIn(b'R281', result.stderr)

    def test_reject_wrong_build_modes(self):
        for flags in [(ENABLED[0],), (ENABLED[1],), (ENABLED[0], '-DNX769J_HFS_SHADOW=0'),
                      (ENABLED[1], '-DNX769J_HFS_LS_REBUILD=0'),
                      (*ENABLED, '-DNX769J_HFS_SESSION_TRIAL=1'),
                      (*ENABLED, '-DNX769J_HFS_PERSONA_ARCHIVE=1')]:
            with self.subTest(flags=flags):
                result = subprocess.run([CC, '-E', '-x', 'c', *flags, INC.name],
                                        cwd=self.work, capture_output=True)
                self.assertNotEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main()
