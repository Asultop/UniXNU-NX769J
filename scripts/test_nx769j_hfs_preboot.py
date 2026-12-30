"""Exercise the HFSX Cryptex reuse hook and its real relative lookup helper."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CC = os.environ.get('CC') or shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
DIRS = ('var', 'ngpu', 'preboot', 'Cryptexes', 'OS', 'System', 'usr')


def child_helper():
    source = runpy.run_path(str(ROOT / 'scripts/test_nx769j_runtime.py'))['additions']()
    start = source.index('static int\nnx769j_ram_child(')
    return source[start:source.index('\n}', start) + 2]


def binding_source():
    patches = ROOT / 'patches/xnu-12377'

    def postimage(name):
        lines = (patches / f'nx769j-resident-{name}.patch').read_text(encoding='utf-8').splitlines()
        return '\n'.join(line[1:] for line in lines if line.startswith((' ', '+')))

    preboot = postimage('hfs-preboot')
    call = preboot.index('native_cryptex_os_view(')
    start = preboot.rindex('#if defined(NX769J_HFS_PREBOOT)', 0, call)
    guard = preboot[start:preboot.index('#endif', call) + len('#endif')]
    runtime = preboot.index('nx769j_d94_runtime(p, scratch,')
    start = preboot.rindex('#if defined(NX769J_HFS_PREBOOT)', 0, runtime)
    dispatch = preboot[start:preboot.index('#endif', runtime) + len('#endif')]
    addon = next(line for line in postimage('hfs').splitlines()
                 if 'native_gpu_addon_prepare(p, scratch,' in line)
    return BINDING.replace('@guard@', guard).replace('@dispatch@', dispatch).replace('@addon@', addon)


BINDING = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>

static int legacy_calls, runtime_calls, runtime_error, status;
static void native_cryptex_os_view(int p, int scratch)
{
    assert(p == 1 && scratch == 2);
    ++legacy_calls;
    status = 0;
}

static void native_gpu_addon_prepare(int p, int scratch, bool persistent)
{
    (void)persistent;
@guard@
}

#ifdef NX769J_D94_RUNTIME
static void nx769j_d94_runtime(int p, int scratch, int data_root, int data_mount)
{
    assert(p == 1 && scratch == 2 && data_root == 3 && data_mount == 4);
    ++runtime_calls;
    status = runtime_error;
}
#endif

static void check(int hfs, int rejection, int expected_calls)
{
    int p = 1, scratch = 2, data_root = 3, data_mount = 4, error = 0;
    legacy_calls = runtime_calls = 0;
    runtime_error = rejection;
    status = EINVAL;
@dispatch@
@addon@
    assert(runtime_calls == 1 && legacy_calls == expected_calls);
    assert(status == (expected_calls ? 0 : rejection));
}

int main(void)
{
    check(1, 0, EXPECT_LEGACY);
    check(1, EACCES, EXPECT_LEGACY);
    check(0, 0, 1);
    return 0;
}
'''


# Model only read-only operations. The caller owns the Data root reference.
VFS = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NX769J_HFS_PREBOOT 1
#define NULLVP NULL
#define MNT_RDONLY 1
#define MNT_JOURNALED 0x00800000
#define MNT_NOATIME 0x10000000
#define VNODE_LOOKUP_NOCROSSMOUNT 2
#define VNODE_LOOKUP_NOFOLLOW_ANY 8
#define vfs_context_current() NULL
#define vnode_mount(v) ((v)->mp)
#define vnode_mountedhere(v) ((v)->cover)
#define vnode_isvroot(v) ((v)->root)
#define vnode_isdir(v) ((v)->kind == VDIR)
#define vnode_isreg(v) ((v)->kind == VREG)
#define vfs_statfs(m) (m)
#define vfs_flags(m) ((m)->flags)
#define vfs_isrdonly(m) (vfs_flags(m) & MNT_RDONLY)

enum { VDIR, VREG, VLNK };
enum { DATA, NGPU, PREBOOT, CRYPTEXES, OS, SYSTEM, USR, COUNT };
enum { A_va_uid=1, A_va_gid=2, A_va_mode=4, A_va_flags=8, A_va_acl=16,
       A_va_dirlinkcount=32, A_va_nchildren=64 };
#define VATTR_INIT(a) memset((a), 0, sizeof(*(a)))
#define VATTR_WANTED(a,f) ((a)->wanted |= A_##f)
#define VATTR_IS_SUPPORTED(a,f) ((a)->supported & A_##f)
#define VATTR_IS(a,f,x) (VATTR_IS_SUPPORTED(a,f) && (a)->f == (x))
#define VATTR_IS_NOT(a,f,x) (VATTR_IS_SUPPORTED(a,f) && (a)->f != (x))
struct vnode_attr {
    unsigned wanted, supported, va_uid, va_gid, va_mode, va_flags;
    uint64_t va_dirlinkcount, va_nchildren;
    void *va_acl;
};
typedef void *vfs_context_t;
typedef struct mount { const char *f_fstypename; unsigned flags; } *mount_t;
typedef struct node {
    const char *name;
    int parent, refs, kind, root, lookup_error, attr_error;
    mount_t mp, cover;
    struct vnode_attr attrs;
    unsigned unsupported;
} *vnode_t;
static struct mount hfs = {"hfs", MNT_JOURNALED | MNT_NOATIME}, foreign = {"hfs", MNT_JOURNALED};
static struct node nodes[COUNT], replacement;
static vnode_t named = &nodes[PREBOOT];
static int path_error, path_checks, acl_count;

static int vnode_lookupat(const char *name, int flags, vnode_t *out, vfs_context_t ctx, vnode_t parent)
{
    assert(!ctx && parent->refs && parent->mp == &hfs && !parent->cover);
    assert(flags == (VNODE_LOOKUP_NOFOLLOW_ANY | VNODE_LOOKUP_NOCROSSMOUNT));
    for (int i = NGPU; i < COUNT; ++i) {
        vnode_t v = &nodes[i];
        if (&nodes[v->parent] != parent || strcmp(name, v->name)) continue;
        if (v->lookup_error) return v->lookup_error;
        if (v->kind == VLNK) return ELOOP;
        ++v->refs;
        *out = v;
        return 0;
    }
    return ENOENT;
}

static int vnode_lookup(const char *path, int flags, vnode_t *out, vfs_context_t ctx)
{
    assert(!ctx && flags == VNODE_LOOKUP_NOFOLLOW_ANY);
    assert(!strcmp(path, "/private/var/ngpu/preboot") && nodes[PREBOOT].refs);
    ++path_checks;
    if (path_error) return path_error;
    ++named->refs;
    *out = named;
    return 0;
}

static void vnode_put(vnode_t v)
{
    assert(v && v->refs > 0);
    --v->refs;
}

static int vnode_getattr(vnode_t v, struct vnode_attr *a, vfs_context_t ctx)
{
    assert(!ctx && v->refs && v->mp == &hfs && !v->cover && vnode_isdir(v));
    unsigned supported = a->wanted & ~v->unsupported;
    *a = v->attrs;
    a->supported = supported;
    if (VATTR_IS_NOT(a, va_acl, NULL)) ++acl_count;
    return v->attr_error;
}

static void kauth_acl_free(void *acl)
{
    assert(acl == &acl_count && acl_count == 1);
    --acl_count;
}
'''


CASES = r'''
#include "Nx769jPrebootReuse.inc"

int main(int argc, char **argv)
{
    assert(argc == 3);
    const char *scenario = argv[1];
    int index = atoi(argv[2]);
    assert(index >= DATA && index < COUNT);
    const char *names[] = {"var", "ngpu", "preboot", "Cryptexes", "OS", "System", "usr"};
    const int parents[] = {DATA, DATA, NGPU, PREBOOT, CRYPTEXES, OS, OS};
    for (int i = DATA; i < COUNT; ++i) {
        nodes[i] = (struct node){.name=names[i], .parent=parents[i], .mp=&hfs,
            .root=i == DATA, .refs=i == DATA, .kind=VDIR,
            .attrs={.va_mode=040755, .va_dirlinkcount=1}};
        if (i != DATA) ++nodes[parents[i]].attrs.va_nchildren;
    }
    vnode_t v = &nodes[index];
    bool valid = false;
    int expected = 0;
    if (!strcmp(scenario, "valid")) valid = true;
    else if (!strcmp(scenario, "siblings")) { v->attrs.va_nchildren += 7; valid = true; }
    else if (!strcmp(scenario, "readonly")) hfs.flags |= MNT_RDONLY;
    else if (!strcmp(scenario, "unjournaled")) hfs.flags &= ~MNT_JOURNALED;
    else if (!strcmp(scenario, "wrong-fs")) hfs.f_fstypename = "apfs";
    else if (!strcmp(scenario, "not-root")) v->root = 0;
    else if (!strcmp(scenario, "covered")) v->cover = &foreign;
    else if (!strcmp(scenario, "mount-root")) v->root = 1;
    else if (!strcmp(scenario, "cross-mount")) v->mp = &foreign;
    else if (!strcmp(scenario, "missing")) { v->name = "other"; expected = ENOENT; }
    else if (!strcmp(scenario, "symlink")) { v->kind = VLNK; expected = ELOOP; }
    else if (!strcmp(scenario, "file")) v->kind = VREG;
    else if (!strcmp(scenario, "lookup-io")) v->lookup_error = expected = EIO;
    else if (!strcmp(scenario, "attrs-io")) v->attr_error = expected = EIO;
    else if (!strcmp(scenario, "uid")) v->attrs.va_uid = 501;
    else if (!strcmp(scenario, "gid")) v->attrs.va_gid = 501;
    else if (!strcmp(scenario, "writable")) v->attrs.va_mode = 040775;
    else if (!strcmp(scenario, "setuid")) v->attrs.va_mode = 044755;
    else if (!strcmp(scenario, "private")) v->attrs.va_mode = 040700;
    else if (!strcmp(scenario, "flags")) v->attrs.va_flags = 1;
    else if (!strcmp(scenario, "acl")) v->attrs.va_acl = &acl_count;
    else if (!strcmp(scenario, "acl-io")) { v->attrs.va_acl = &acl_count; v->attr_error = expected = EIO; }
    else if (!strcmp(scenario, "hardlink")) v->attrs.va_dirlinkcount = 2;
    else if (!strcmp(scenario, "extra")) ++v->attrs.va_nchildren;
    else if (!strcmp(scenario, "short")) --v->attrs.va_nchildren;
    else if (!strcmp(scenario, "overflow")) v->attrs.va_nchildren += UINT64_C(1) << 32;
    else if (!strncmp(scenario, "unsupported-", 12)) v->unsupported = 1u << atoi(scenario + 12);
    else if (!strcmp(scenario, "redirect")) { replacement = nodes[PREBOOT]; named = &replacement; }
    else if (!strcmp(scenario, "path-io")) path_error = expected = EIO;
    else assert(0);

    int error = nx769j_hfs_preboot_tree(&nodes[DATA]);
    assert((error == 0) == valid);
    if (expected) assert(error == expected);
    if (valid) assert(path_checks);
    assert(!replacement.refs && !acl_count);
    for (int i = DATA; i < COUNT; ++i) assert(nodes[i].refs == (i == DATA));
    return 0;
}
'''


@unittest.skipUnless(CC, 'requires a host C compiler')
class HfsPrebootTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.exe = Path(tmp.name) / 'preboot.exe'
        subprocess.run([CC, '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wshadow',
                        '-I', ROOT / 'package/storage', '-x', 'c', '-', '-o', cls.exe],
                       input=VFS + child_helper() + CASES, text=True, check=True, cwd=tmp.name)

    def check(self, scenarios, directories=DIRS[:1]):
        for scenario in scenarios:
            for directory in directories:
                with self.subTest(scenario=scenario, directory=directory):
                    result = subprocess.run([self.exe, scenario, str(DIRS.index(directory))],
                                            cwd=self.exe.parent, capture_output=True, text=True, timeout=5)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_existing_tree_and_unpublished_siblings(self):
        self.check(['valid'])
        self.check(['siblings'], ['ngpu'])

    def test_cryptex_binding_owner(self):
        source = binding_source()
        exe = self.exe.with_name('binding.exe')
        for mode in (1, 0, None):
            with self.subTest(preboot=mode):
                flags = [] if mode is None else [f'-DNX769J_HFS_PREBOOT={mode}']
                cmd = [CC, '-std=c11', '-Wall', '-Wextra', '-Werror', *flags,
                       f'-DEXPECT_LEGACY={int(mode != 1)}', '-x', 'c', '-']
                if mode == 1:
                    result = subprocess.run([*cmd, '-fsyntax-only'], input=source, text=True,
                                            cwd=exe.parent, capture_output=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('HFSX preboot requires the D94 runtime', result.stderr)
                subprocess.run([*cmd, '-DNX769J_D94_RUNTIME=1', '-o', exe],
                               input=source, text=True, check=True, cwd=exe.parent)
                subprocess.run([exe], check=True, cwd=exe.parent, timeout=5)

    def test_data_volume_and_bind_source(self):
        self.check(['readonly', 'unjournaled', 'wrong-fs', 'not-root', 'covered', 'redirect', 'path-io'])

    def test_every_relative_lookup(self):
        self.check(['missing', 'file', 'symlink', 'lookup-io', 'covered', 'mount-root', 'cross-mount'], DIRS[1:])

    def test_every_directory_metadata(self):
        self.check(['attrs-io', 'uid', 'gid', 'writable', 'setuid', 'private', 'flags', 'acl', 'acl-io',
                    'hardlink', *(f'unsupported-{bit}' for bit in range(6))], DIRS[1:])

    def test_exact_published_tree(self):
        self.check(['extra', 'overflow', 'unsupported-6'], DIRS[2:])
        self.check(['short'], DIRS[2:5])


if __name__ == '__main__':
    unittest.main()
