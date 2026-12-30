"""Check bounded service observations.

NX769J_ACCOUNTING_XNU selects the R330 input tree. NX769J_ACCOUNTING_ROOT
selects the optional unmounted 24A446 system APFS image on Linux.
"""
import ast
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest

if __package__:
    from . import test_nx769j_biomed_footprint as original
    from .nx769j_biomed_footprint import analyze
else:
    import test_nx769j_biomed_footprint as original
    from nx769j_biomed_footprint import analyze


PATCH = original.PATCH.with_name('nx769j-resident-service-accounting.patch')
FD, VFS, TASK = 'bsd/kern/kern_descrip.c', 'bsd/vfs/kpi_vfs.c', 'osfmk/kern/task.c'
CC = os.getenv('CC') or shutil.which('gcc') or shutil.which('clang')


def apply(root, paths):
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent))
    command = ['git', '-c', 'core.autocrlf=false', 'apply', '--whitespace=error',
               *('--include='+p for p in paths)]
    before = [(root/p).read_bytes() for p in paths]
    subprocess.run([*command, PATCH], cwd=root, check=True, env=env)
    result = [(root/p).read_text() for p in paths]
    for p, content in zip(paths, before):
        if (root/p).read_bytes() == content:
            raise AssertionError(f'unchanged file {p}')
    subprocess.run([*command, '-R', PATCH], cwd=root, check=True, env=env)
    if before != [(root/p).read_bytes() for p in paths]:
        raise AssertionError('patch did not reverse cleanly')
    return result


def execute(root, code, development=True):
    source, exe = root/'fixture.c', root/'fixture.exe'
    source.write_text(code)
    subprocess.run([CC, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function',
                    f'-DDEVELOPMENT={int(development)}', *shlex.split(os.getenv('CFLAGS', '')),
                    '-UNDEBUG', '-O2', source, '-o', exe], check=True, timeout=30)
    return subprocess.check_output([exe], timeout=15).replace(b'\r', b'')


ACTIVITY = r'''
#include <stdint.h>
static unsigned long long counter_load(const unsigned long long *v) { return *v; }
static int ledger_get_entries(ledger_t l,int id,int opts,ledger_amount_t *in,ledger_amount_t *out) {
    assert(opts==LEO_NO_SETTLE && (id==0 || id==4));
    *out=l[4]/2;
    *in=l[id]+*out;
    return KERN_SUCCESS;
}
'''


FILE_STUB = r'''
#define ENOTSUP 45
#define EBADF 9
#define ENOENT 2
#define DTYPE_VNODE 1
#define F_GETPROTECTIONCLASS 63
#define VATTR_INIT(v) memset(v,0,sizeof(*v))
#define VATTR_WANTED(v,k) ((v)->active=true)
struct file {int f_type; vnode_t node;};
static int refs,locked,support,native;
#define fp_get_data(fp) ((fp)->node)
#define proc_fdunlock(p) do { assert(locked); locked=0; } while(0)
static int vnode_getwithref(vnode_t vp) {assert(vp && !locked && !refs); ++refs; return 0;}
static void vnode_put(vnode_t vp) {assert(vp && !locked && refs==1); --refs;}
static int attr(vnode_t vp,struct vnode_attr *va) {
    assert(vp && refs && va->active);
    if (support) VATTR_RETURN(va,va_dataprotect_class,3);
    return native;
}
#define VNOP_GETATTR(v,a,c) attr(v,a)
static int query(proc_t p, struct file *fp, int *retval) {
    (void)p;
    int error=0;
    vnode_t vp;
    locked=1;
    switch (F_GETPROTECTIONCLASS) {
'''
FILE_CASES = r'''
    }
out:
    locked=0;
outdrop:
    assert(!locked && !refs);
    return error;
}
static void check(struct file *fp,int status,int value) {
    int result=-1;
    assert(query(&caller,fp,&result)==status && result==value);
}
int main(void) {
    struct mount h={42,0,"hfs"};
    struct vnode vnode={&h,2};
    struct file file={DTYPE_VNODE,&vnode};
    nx769j_ram_class_d_enable(&h);
    caller.p_name="lsd";
    check(&file,0,4);
    support=1;check(&file,0,3);support=0;
    native=13;check(&file,13,-1);native=0;
    file.f_type=0;check(&file,EBADF,-1);file.f_type=DTYPE_VNODE;
    h.flags=MNT_RDONLY|MNT_ROOTFS;h.id=43;h.f_fstypename="apfs";
    caller.p_name="lsd-helper";check(&file,45,-1);
    caller.p_name="lsd";check(&file,45,-1);
    native=45;check(&file,45,-1);native=0;
    h.flags=MNT_CPROTECT;h.id=42;h.f_fstypename="hfs";check(&file,45,-1);
    h.id=43;h.flags=0;vnode.kind=1;h.f_fstypename="bindfs";check(&file,45,-1);
    h.f_fstypename="unlisted-volume";check(&file,45,-1);
    vnode.mp=NULL;check(&file,45,-1);
    vnode.mp=&h;h.f_fstypename="ramfs";
    for(int i=0;i<40;i++) check(&file,45,-1);
    return 0;
}
'''


ROOT_CLASSES = r'''
int main(int argc,char **argv) {
    assert(argc==2);
    int fd=open(argv[1],O_RDONLY|O_NOFOLLOW);
    struct stat st;
    assert(fd>=0 && !fstat(fd,&st) && S_ISREG(st.st_mode));
    struct apfs_dev dev={&fd,st.st_size,disk,disk,NULL};
    struct apfs_nx nx;
    struct apfs_vol vol;
    assert(!apfs_nx_open(&nx,&dev) && !apfs_vol_open(&nx,0,&vol));
    const uint8_t uuid[16]={0xe3,0xf4,0xae,0xd0,0x44,0x54,0x4d,0x5b,
                            0x83,0x3c,0xe2,0x7e,0x99,0xc4,0xf6,0x7b};
    assert(!memcmp(vol.volume_uuid,uuid,16) && vol.fs_flags==APFS_FS_UNENCRYPTED);
    struct apfs_cursor cur;
    struct apfs_rec rec;
    assert(!apfs_seek(&vol.tree,0,0,&cur));
    unsigned files=0,nonzero=0,explicit_class=0,attrs=0,records=0;
    int err;
    while((err=apfs_cursor_next(&cur,&rec))==0) {
        ++records;
        if(rec.type==APFS_TYPE_INODE) {
            struct apfs_j_inode_val inode;
            assert(rec.val && rec.val_len>=sizeof(inode));
            memcpy(&inode,rec.val,sizeof(inode));
            if((inode.mode&APFS_S_IFMT)!=APFS_S_IFREG) continue;
            ++files;
            if(inode.default_protection_class) ++nonzero;
            if(inode.internal_flags&APFS_INODE_PROT_CLASS_EXPLICIT) ++explicit_class;
        } else if(rec.type==APFS_TYPE_XATTR) {
            const char attr[]="com.apple.system.cprotect";
            const size_t offset=offsetof(struct apfs_j_xattr_key,name);
            if(rec.key_len>=offset+sizeof(attr) && !memcmp(rec.key+offset,attr,sizeof(attr))) ++attrs;
        }
    }
    assert(err==ENOENT && files==vol.num_files);
    printf("24A446 APFS records=%u files=%u nonzero=%u explicit=%u cprotect=%u\n",
           records,files,nonzero,explicit_class,attrs);
    assert(records==1398481 && files==227414 && !nonzero && !explicit_class && !attrs);
    apfs_nx_close(&nx);
    close(fd);
    return 0;
}
'''


class Accounting(unittest.TestCase):
    def test_scope(self):
        lines = PATCH.read_text().splitlines()
        self.assertEqual([s for s in lines if s.startswith('diff --git ')],
                         [f'diff --git a/{p} b/{p}' for p in (FD, VFS, TASK)])
        self.assertFalse(any(s.startswith('-') and not s.startswith('--- ') for s in lines))
        self.assertNotIn('LEO_SETTLE', PATCH.read_text())
        series = PATCH.with_name('series').read_text().splitlines()
        self.assertEqual(series.count(PATCH.name), 1)
        for name in ('nx769j-resident-biomed-footprint.patch', 'nx769j-resident-hfs-file-class.patch'):
            self.assertLess(series.index(name), series.index(PATCH.name))

    def test_class_decode(self):
        raw = b'NX769J LSDCLASS n=1 pid=107 fs=apfs reg=1 dir=0 owner=0 ro=1 cp=0 root=1 getattr=0\n'
        prefix = b'[   87.127385]: '
        var = b'NX769J VAR proc=lsd pid=107 sc=38 op=0 errno=45\n'
        other = var.replace(b'38 op=0', b'92 op=3f')
        data = prefix+raw+raw+prefix+var+var+prefix+other+other
        data += prefix+var.replace(b'proc=lsd',b'proc=lsd2') + prefix+other.replace(b'op=3f',b'op=40')
        result = analyze(data.replace(b'getattr=', b'get\r\nNX769J WD ACK 12345678\r\nattr='))['lsd']
        self.assertEqual(result['unsupported'], [dict(pid=107,crossarch_trap=1,getprotectionclass=1)])
        self.assertEqual(len(result['fd_samples']), 1)
        self.assertEqual(result['fd_samples'][0]['getattr_errno'], 0)
        for bad in (raw.replace(b'n=1', b'n=9'), raw.replace(b'fs=apfs', b'fs=other2'),
                    raw.replace(b'dir=0', b'dir=1'), raw.replace(b'getattr=0', b'getattr=13'),
                    raw + raw.replace(b'getattr=0', b'getattr=45')):
            out = analyze(bad)['lsd']
            self.assertTrue(out['invalid_rows'])
            self.assertFalse(out['fd_samples'])

    @unittest.skipUnless(CC, 'host C compiler required')
    def test_biomed_hook(self):
        blocks = original.PATCH.read_text().split('\n@@ ')[1:]
        hook, call = ['\n'.join(s[1:] for s in b.splitlines() if s.startswith('+')) for b in blocks]
        stub = original.STUB.replace('unsigned map;', 'unsigned map; unsigned long long faults,pageins,cow_faults;')
        main = original.MAIN.replace('data,4096}', 'data,4096,0,0,0}').replace(
            'data[4]=(10', 'task.faults=90+i*53; task.pageins=10+i*9; task.cow_faults=15+i*8; data[4]=(10')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/TASK).parent.mkdir(parents=True)
            (root/TASK).write_bytes((hook+'\n').encode())
            updated, = apply(root, [TASK])
            body = r'''
static void event(task_t task,bool is_active,bool is_fatal,int warning) {
    const ledger_amount_t enforced_limit=12LL<<20;
    const bool is_warning=warning==LEDGER_WARNING_LEVEL_WARNING;
''' + call + '\n}\nint main(void) {\n' + main
            old = execute(root, stub + hook + body)
            code = stub + ACTIVITY + updated + body
            self.assertEqual(execute(root, code, False), old)
            data = execute(root, code)
        self.assertEqual(len(data.splitlines()), 14)
        self.assertEqual([s for s in data.splitlines() if b'FLOW ' not in s and b'FAULTS ' not in s],
                         old.splitlines())
        report = analyze(data + data + original.MESSAGE)
        self.assertEqual(report['transport']['echoes'], 14)
        delta = report['warning_to_crossing']['activity']
        self.assertEqual((delta['faults'],delta['pageins'],delta['cow']), (53,9,8))
        self.assertEqual(delta['int_in']-delta['int_out'], 2<<20)
        for bad in (data.replace(b'failed=0', b'failed=1',1), data.replace(b'fp_in=',b'fp_in=1',1),
                    data.replace(b'faults=90',b'faults=500'), old):
            result = analyze(bad)
            self.assertNotIn('activity', result['warning_to_crossing'])
            self.assertGreater(result['snapshots'][1]['above_limit_bytes'],0)

    @unittest.skipUnless(CC and os.getenv('NX769J_ACCOUNTING_XNU'), 'set NX769J_ACCOUNTING_XNU to R330 release-src')
    def test_real_fd_branch(self):
        # Use the existing VFS model without importing the image packaging tools.
        defs = ast.parse(Path(__file__).with_name('test_nx769j_supervised_profile.py').read_text())
        model = next(ast.literal_eval(x.value) for x in defs.body if isinstance(x,ast.Assign)
                     and getattr(x.targets[0],'id',None)=='MODEL')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for p in (FD,VFS,TASK):
                (root/p).parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(Path(os.environ['NX769J_ACCOUNTING_XNU'])/p, root/p)
            fd,vfs,_ = apply(root, [FD,VFS,TASK])
            scope = vfs[vfs.index('static uint64_t nx769j_ram_mount_id;'):
                        vfs.index('#if 0',vfs.index('nx769j_native_file_class('))]
            switch = fd[fd.index('case F_GETPROTECTIONCLASS:'):fd.index('case F_SETPROTECTIONCLASS:')]
            code = model + '\n#define MNT_ROOTFS 0x4000\n' + scope + FILE_STUB + switch + FILE_CASES
            self.assertNotIn(b'LSDCLASS', execute(root, code, False))
            data = execute(root, code)
        self.assertEqual(data.count(b'LSDCLASS'),8)
        self.assertNotIn(b'unlisted-volume',data)
        records = analyze(data)['lsd']['fd_samples']
        self.assertEqual([r['fs'] for r in records], ['apfs','apfs','hfs','bindfs','other','none','ramfs','ramfs'])
        self.assertEqual([r['getattr_errno'] for r in records], [0,45,0,0,0,0,0,0])
        self.assertTrue(records[0]['root'] and records[0]['read_only'])
        self.assertTrue(records[2]['owner_data'] and records[2]['protected'])
        self.assertTrue(records[3]['directory'])

    @unittest.skipUnless(CC and os.name == 'posix' and os.getenv('NX769J_ACCOUNTING_ROOT'),
                         'set NX769J_ACCOUNTING_ROOT to the unmounted 24A446 APFS root')
    def test_system_volume_classes(self):
        image = Path(os.environ['NX769J_ACCOUNTING_ROOT']).absolute()
        self.assertTrue(image.is_file() and not image.is_symlink())
        cold = runpy.run_path(str(Path(__file__).with_name('test_nx769j_apfs_cold.py')))
        namespace = runpy.run_path(str(Path(__file__).with_name('test_nx769j_apfs_namespace.py')))
        with tempfile.TemporaryDirectory() as tmp:
            stage = namespace['stage_pair'](cold, Path(tmp))
            disk = cold['VOLUME'].split('static void safari_first')[0]
            code = '#include <assert.h>\n#include <errno.h>\n#include <stdio.h>\n#include <string.h>\n'
            code += '#include <stddef.h>\n#include "apfs_lib.h"\n' + disk + ROOT_CLASSES
            subprocess.run([CC, '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror',
                            '-Wno-unused-parameter', '-Wno-sign-compare', '-pthread',
                            *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG', '-x', 'c', '-',
                            'apfs_lib.c', 'apfs_zbitmap.c', '-l:libdeflate.so.0', '-lz',
                            '-lcrypto', '-o', 'classes'], input=code, text=True, cwd=stage, check=True)
            subprocess.run([stage/'classes', image], cwd=stage, check=True, timeout=120)


if __name__ == '__main__':
    unittest.main()
