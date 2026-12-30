"""Exercise the optional 24A446 root identity patch without a filesystem mount.

The optional --gate CACHE ROLLBACK replay requires Unicorn and the saved
24A446 owner cache. It stops before the alias comparison and makes no LS
calls. The app and new root device numbers are modeled inputs.
"""
from hashlib import sha256
import json
from pathlib import Path
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches/xnu-12377/nx769j-resident-root-identity.patch'


def additions(text, unique):
    """Extract the actual added C in one unified diff hunk."""
    blocks = [b for b in re.split(r'(?m)^@@ .*?@@.*?$', text) if unique in b]
    if len(blocks) != 1:
        raise ValueError(f'Expected a single hunk for {unique}')
    return ''.join(line[1:] + '\n' for line in blocks[0].splitlines()
                   if line.startswith('+') and not line.startswith('+++'))


SHIM = r"""
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define dev_t int32_t
#define ssize_t intptr_t
#define fsid_t test_fsid_t
typedef struct { int32_t val[2]; } fsid_t;
struct stat64 { dev_t st_dev; uint64_t st_ino; };
struct stat { dev_t st_dev; uint32_t st_ino; };
typedef struct mount *mount_t;
typedef struct vnode *vnode_t;
struct mount {
    unsigned mnt_flag;
    vnode_t mnt_vnodecovered;
    struct { fsid_t f_fsid; char f_fstypename[8]; } mnt_vfsstat;
};
struct vnode { unsigned v_flag; mount_t v_mount, v_mountedhere; };
typedef struct proc { char p_comm[16]; } *proc_t;
typedef struct context { proc_t owner; } *vfs_context_t;
#define vfs_context_proc(ctx) ((ctx)->owner)
typedef struct { uint32_t commonattr, rest[4]; } attribute_set_t;
struct _attrlist_buf { char *base; attribute_set_t actual; };
struct attrreference { uint32_t offset, size; };
struct vnode_attr { int valid; uint64_t va_fileid; };
#define VATTR_IS_SUPPORTED(v,f) ((v)->valid)
#define UIO_SEG_IS_USER_SPACE(v) (v)
#define uio_isuserspace(v) (v)
enum { MNT_UNION=1, MNT_RDONLY=2, MNT_ROOTFS=4, VROOT=8, NODEV=-1,
       FSOPT_RETURN_REALDEV=0x200, ATTR_CMN_NAME=1, ATTR_CMN_DEVID=2,
       ATTR_CMN_FSID=4, ATTR_CMN_FULLPATH=0x08000000, ATTR_CMN_ERROR=0x20000000 };
#define ATTR_CMN_RETURNED_ATTRS 0x80000000u
volatile int native_owner_cache_status, native_owner_cache_authorized = 1;
volatile int native_owner_cache_root_recheck = 1, native_owner_cache_native_union = 1;
volatile uintptr_t native_owner_cache_original_root, native_owner_cache_current_root;
volatile dev_t native_owner_cache_selected_device = 0x1000001;
volatile dev_t native_owner_cache_mounted_device = 0x1000001;
dev_t nx769j_resident_device(unsigned i) { return 0x1000000 + (dev_t)i; }
vnode_t rootvnode;
"""

CASES = r"""
int main(void)
{
    struct mount lower = { MNT_ROOTFS|MNT_RDONLY, NULL, { {{0x1000000,7}}, "apfs" } };
    struct vnode covered = { VROOT, &lower, NULL };
    struct mount upper = { MNT_UNION|MNT_RDONLY, &covered, { {{0x1000001,7}}, "apfs" } };
    struct vnode top = { VROOT, &upper, NULL };
    struct vnode app = { 0, &lower, NULL }, cache = { 0, &upper, NULL };
    struct mount bind = { MNT_UNION|MNT_RDONLY, &app, { {{0x3000001,7}}, "bindfs" } };
    struct mount data = { 0, &app, { {{0x1000002,3}}, "hfs" } };
    struct vnode alias = { VROOT, &bind, NULL }, var = { VROOT, &data, NULL };
    covered.v_mountedhere = &upper;
    rootvnode = &top;
    native_owner_cache_original_root = (uintptr_t)&covered;
    native_owner_cache_current_root = (uintptr_t)&top;
    int projected = NX769J_ROOT_IDENTITY == 1 || NX769J_ROOT_IDENTITY == 3;
    mount_t visible = projected ? &lower : &upper;
    assert(file_query(&top, 0, 0, 1) == visible);
    assert(file_query(&top, 1, 0, 1) == &upper);
    assert(file_query(&top, 0, 0, 0) == &upper);
    assert(file_query(&top, 0, 1, 1) == &upper);
    assert(volume_query(&top, 0, 1) == visible);
    assert(volume_query(&top, FSOPT_RETURN_REALDEV, 1) == &upper);
    assert(volume_query(&top, 0, 0) == &upper);
    assert(volume_query(&covered, 0, 1) == &lower);
    assert(file_query(&app, 0, 0, 1) == &lower);
    assert(file_query(&cache, 0, 0, 1) == &upper);
    assert(file_query(&alias, 0, 0, 1) == &bind);
    assert(file_query(&var, 0, 0, 1) == &data);
#if NX769J_ROOT_IDENTITY
    assert(!nx769j_user_root_identity(&data, NULL));
    assert(!nx769j_user_root_identity(&bind, NULL));
    assert(!nx769j_user_root_identity(&upper, &cache));
    assert(!nx769j_user_root_identity(&lower, &top));
    assert(!!nx769j_user_root_identity(&upper, NULL) == projected);
    struct stat64 wide = {0x1000001,2}, wrong = {0x1000001,7};
    struct stat narrow = {0x1000001,2};
    nx769j_user_root_stat(&top, &wide, 1);
    nx769j_user_root_stat(&top, &narrow, 0);
    nx769j_user_root_stat(&top, &wrong, 1);
    assert(wide.st_dev == visible->mnt_vfsstat.f_fsid.val[0] && wide.st_ino == 2);
    assert(narrow.st_dev == wide.st_dev && narrow.st_ino == 2 && wrong.st_dev == 0x1000001);
    struct stat64 a = {0x1000000,42}, c = {0x1000001,42};
    nx769j_user_root_stat(&app, &a, 1);
    nx769j_user_root_stat(&cache, &c, 1);
    assert(a.st_dev != c.st_dev && a.st_ino == c.st_ino);
#define REJECT(lvalue, bad) do { \
    __typeof__(lvalue) old = (lvalue); (lvalue) = (bad); \
    assert(!nx769j_user_root_identity(&upper, &top)); (lvalue) = old; \
} while (0)
    REJECT(native_owner_cache_status, 5);
    REJECT(native_owner_cache_authorized, 0);
    REJECT(native_owner_cache_root_recheck, 0);
    REJECT(native_owner_cache_native_union, 0);
    REJECT(native_owner_cache_selected_device, 0x1000000);
    REJECT(native_owner_cache_mounted_device, -1);
    REJECT(native_owner_cache_original_root, 0);
    REJECT(native_owner_cache_current_root, 0);
    REJECT(rootvnode, &var);
    REJECT(upper.mnt_vnodecovered, &alias);
    REJECT(covered.v_mountedhere, NULL);
    REJECT(upper.mnt_flag, MNT_UNION);
    REJECT(lower.mnt_flag, MNT_RDONLY);
    REJECT(lower.mnt_flag, MNT_ROOTFS);
    REJECT(lower.mnt_vfsstat.f_fstypename[0], 'x');
    REJECT(upper.mnt_vfsstat.f_fsid.val[0], 0x1000000);
    REJECT(lower.mnt_vfsstat.f_fsid.val[0], 0x1000001);
#if NX769J_ROOT_IDENTITY != 3
    struct proc owner = {"lsd"};
    struct context ctx = {NULL};
    struct vnode_attr file = {1,0x0fffffff00086c6cULL};
    char buf[44] = {0};
    struct _attrlist_buf ab = {buf, {ATTR_CMN_RETURNED_ATTRS|ATTR_CMN_NAME|
        ATTR_CMN_FSID|ATTR_CMN_DEVID|ATTR_CMN_FULLPATH,{0}}};
    memcpy(buf+36, &visible->mnt_vfsstat.f_fsid, 8);
    nx769j_root_attr_sample(NULL,&top,&ab,44,0,0,NULL,"/",1);
    nx769j_root_attr_sample(&ctx,&top,&ab,44,0,0,NULL,"/",1);
    ctx.owner = &owner;
    nx769j_root_attr_sample(&ctx,&top,&ab,43,0,0,NULL,"/",1);
    nx769j_root_attr_sample(&ctx,&top,&ab,44,0,0,NULL,"/",1);
    nx769j_root_attr_sample(&ctx,&top,&ab,44,0,0,NULL,"/",1);
    memcpy(buf+36, &lower.mnt_vfsstat.f_fsid, 8);
    const char *path="/Applications/MobileCal.app";
    nx769j_root_attr_sample(&ctx,&app,&ab,44,0,0,&file,path,strlen(path));
    nx769j_root_attr_sample(&ctx,&alias,&ab,44,0,0,&file,path,strlen(path));
    file.va_fileid++;
    nx769j_root_attr_sample(&ctx,&app,&ab,44,1,0,&file,"other",5);
#endif
#endif
    assert(upper.mnt_vfsstat.f_fsid.val[0] == 0x1000001 && lower.mnt_vfsstat.f_fsid.val[0] == 0x1000000);
    assert(top.v_mount == &upper && covered.v_mount == &lower && rootvnode == &top);
    rootvnode = NULL;
    native_owner_cache_original_root = native_owner_cache_current_root = 0;
    return 0;
}
"""


def harness(text):
    identity = additions(text, 'nx769j_user_root_identity(mount_t upper,')
    sample = additions(text, 'static unsigned seen;')
    file = additions(text, 'mount_t report_mnt = is_realdev').split('error = attr_pack_common')[0]
    volume = additions(text, 'mount_t report_mnt = mnt;').split('ATTR_PACK4(ab, report_mnt')[0]
    return (SHIM + identity + sample + """
static mount_t file_query(vnode_t vp, int is_realdev, int is_bulk, int auio) {
    mount_t mp = vp->v_mount;
""" + file + """
    return report_mnt ? report_mnt : vp->v_mount;
}
static mount_t volume_query(vnode_t vp, unsigned options, int segflg) {
    mount_t mnt = vp->v_mount;
""" + volume + """
    return report_mnt;
}
""" + CASES)


class RootIdentity(unittest.TestCase):
    def test_boundaries(self):
        text = PATCH.read_text(encoding='utf-8')
        self.assertEqual(re.findall(r'^\+\+\+ b/(.*)$', text, re.M),
                         ['bsd/vfs/vfs_syscalls.c', 'bsd/kern/kern_descrip.c', 'bsd/vfs/vfs_attrlist.c'])
        self.assertIn('!error && !needsrealdev && ndp->ni_vp == rootvnode', text)
        self.assertIn('partial_copy ? nx769j_user_root_identity(mp, NULLVP) : NULL', text)
        self.assertNotIn('!root_vp && vp == rootvnode', text)
        self.assertIn('root_vp ? 7 : 6', text)
        self.assertNotIn('cnp', additions(text, 'static unsigned seen;'))
        self.assertNotIn('%s', additions(text, 'static unsigned seen;'))
        self.assertNotIn('NX769J_HFS_', text)
        self.assertNotIn('NX769J_WIDGET_', text)
        self.assertNotIn('.csstore', text)
        self.assertNotIn('nx-widget-ls', text)
        self.assertEqual(text.count('NX769J_ROOT_IDENTITY != 3'), 3)

    def test_projection_observer_and_default(self):
        cc = os.getenv('CC') or shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
        if not cc:
            self.skipTest('A host C compiler is required')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'root.c'
            source.write_text(harness(PATCH.read_text(encoding='utf-8')), encoding='utf-8')
            cmd = [cc, '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                   '-DNX769J_RESIDENT_IO=1', '-DCONFIG_UNION_MOUNTS=1', str(source)]
            binary = Path(tmp) / ('probe.exe' if os.name == 'nt' else 'probe')
            matrix = [(mode, []) for mode in (0, 1, 2, 3, 4)]
            matrix.extend((3, ['-DNX769J_HFS_16G=1', '-DNX769J_HFS_BV4=1',
                               f'-DNX769J_HFS_SHADOW={flag}']) for flag in (0, 1))
            for mode, flags in matrix:
                with self.subTest(mode=mode, flags=flags):
                    built = subprocess.run([*cmd, f'-DNX769J_ROOT_IDENTITY={mode}', *flags, '-o', str(binary)],
                                           capture_output=True, text=True)
                    if mode == 4:
                        self.assertNotEqual(built.returncode, 0)
                        self.assertIn('root identity mode', built.stderr)
                        continue
                    self.assertEqual(built.returncode, 0, built.stderr)
                    image = binary.read_bytes()
                    self.assertEqual(image.count(b'NX769J LSFS project=OS\0'), int(mode == 1))
                    self.assertEqual(image.count(b'NX769J LSFS observe=1\0'), int(mode == 2))
                    self.assertEqual(image.count(b'NX769J LSFS production=OS\0'), int(mode == 3))
                    if mode == 3:
                        for token in (b'NX769J LSFS mode=', b'.csstore', b'nx-widget-ls'):
                            self.assertNotIn(token, image)
                    output = subprocess.check_output([binary], text=True).splitlines()
                    root = '1000000' if mode == 1 else '1000001'
                    self.assertEqual(output, [] if mode in (0, 3) else [
                        f'NX769J LSFS mode={mode} slot=0 real=0 raw=1000001 out={root} full=1',
                        f'NX769J LSFS mode={mode} slot=1 real=0 raw=1000000 out=1000000 full=1'])


def replay_gate(directory, rollback):
    """Run only the 24A446 container reads and state/device comparison."""
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE
    from unicorn import arm64_const as reg
    from nx769j_display_calendar import require
    from nx769j_display_calendar_parent import Store, STORES, pinned
    from nx769j_display_clock_abi import Cache

    cache = Cache(directory, widget_parent=True)
    cpu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    for start, size, digest in (
            (0x186dd5514, 56, '51a7beba399183ccb99e18b2b5f49c3398c5a95897689c46ab8dc4067007394a'),
            (0x186deafa0, 32, '5591387e696525ffbc5675e279a8e588f396c5fdff559d5277e90194921dc700')):
        code = cache.read(start, size)
        require(sha256(code).hexdigest() == digest, 'Unexpected 24A446 comparison')
        page = start & ~4095
        cpu.mem_map(page, 4096, UC_PROT_READ | UC_PROT_WRITE)
        cpu.mem_write(start, code)
        cpu.mem_protect(page, 4096, UC_PROT_READ | UC_PROT_EXEC)
    cpu.mem_map(0x10000, 0x3000, UC_PROT_READ | UC_PROT_WRITE)

    def container(data):
        require(data[2] == 1, 'Expected a mounted container')
        cpu.mem_write(0x10000, data)
        cpu.reg_write(reg.UC_ARM64_REG_SP, 0x12000)
        cpu.reg_write(reg.UC_ARM64_REG_X24, 0x10000)
        cpu.reg_write(reg.UC_ARM64_REG_X21, 0x1100f)
        cpu.reg_write(reg.UC_ARM64_REG_X20, 0x11000)
        cpu.emu_start(0x186dd5514, 0x186dd556c, count=14)
        require(cpu.reg_read(reg.UC_ARM64_REG_PC) == 0x186dd556c and
                cpu.reg_read(reg.UC_ARM64_REG_X23) == 0, 'Unexpected container read')
        return struct.unpack('<Q7xB', cpu.mem_read(0x11000, 16))

    def reaches_alias_check(volume, device):
        # Model only the output scalars in the caller's stack frame.
        cpu.reg_write(reg.UC_ARM64_REG_SP, 0x11000)
        cpu.mem_write(0x11000, struct.pack('<Q7xB', *volume))
        cpu.reg_write(reg.UC_ARM64_REG_X0, 0)
        cpu.reg_write(reg.UC_ARM64_REG_X21, device)
        cpu.emu_start(0x186deafa0, 0x186deafe4, count=8)
        pc = cpu.reg_read(reg.UC_ARM64_REG_PC)
        require(pc in (0x186deafe4, 0x186deafc0), 'Unexpected device comparison')
        return pc == 0x186deafc0

    app_device = 0x01000000
    rows = []
    for spec in STORES:
        db = Store(pinned(rollback, spec))
        tables = {bytes(db.data[pos:pos + 64]).split(b'\0')[0]: pos - 8
                  for pos in db.units(0x14).values()}
        aliases = db.units(tables[b'Alias'])
        volumes = db.units(tables[b'Container'], 20)
        require(set(volumes) == {4}, 'Unexpected volume set')
        pos = volumes[4]
        require(db.value(aliases, db.word(pos + 12)) == b'/', 'Unexpected root alias')
        saved = container(bytes(db.data[pos:pos + 20]))
        require(saved == (0x01000001, 1), 'Unexpected root identity')
        apps = {db.value(aliases, db.word(a)): a for a in db.units(tables[b'Bundle'], 0x250).values()
                if db.word(a + 0xa8) == 2}
        count = existing = projected = 0
        for plugin in db.units(tables[b'Plugin'], 0xec).values():
            path = db.value(aliases, db.word(plugin))
            if not path.startswith(b'/Applications/') or b'.app/' not in path:
                continue
            host = apps[path.rsplit(b'.app/', 1)[0] + b'.app/']
            require(db.word(plugin + 4) == db.word(host + 4) == 4 and db.word(plugin + 0xe0) == 0,
                    'Unexpected application relationship')
            count += 1
            existing += reaches_alias_check(saved, app_device)
            projected += reaches_alias_check((app_device, 1), app_device)
        require(count and existing == 0 and projected == count and
                reaches_alias_check(saved, saved[0]) and not reaches_alias_check((app_device, 0), app_device),
                'Unexpected volume comparison outcome')
        rows.append(dict(file_id=spec[0], extensions_under_applications=count,
                         saved_root_device=hex(saved[0]), reached_alias_with_saved_volume=existing,
                         reached_alias_with_modeled_new_volume=projected))
    return dict(modeled_app_device=hex(app_device), alias_matching_executed=False, stores=rows)


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--gate':
        print(json.dumps(replay_gate(Path(sys.argv[2]), Path(sys.argv[3])), indent=2))
    else:
        unittest.main()
