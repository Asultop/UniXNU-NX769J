"""Exercise the pinned HFSX stage and its real flush code with mock disk errors."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


DEVICE = Path(__file__).resolve().parents[1]
TOOL = runpy.run_path(str(DEVICE / 'scripts/build-nx769j-resident-hfs.py'))
REPO = Path(os.environ.get('NX769J_REFERENCE', DEVICE / '3rds/nx789j-hakios-ios26'))
HOST_CC = shutil.which('cc', path=os.defpath)


def function(text, signature):
    start = text.index('\n' + signature) + 1
    return text[start:text.index('\n}', start) + 2]


class ResidentHfs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.work = Path(tmp.name)
        sources = TOOL['stage'](REPO, DEVICE, cls.work)
        # Some original HFS files contain non-UTF-8 comments.
        cls.files = {p.name: p.read_text(encoding='latin-1') for p in sources}

    def test_source_set(self):
        apfs = runpy.run_path(str(DEVICE / 'scripts/build-nx769j-resident-apfs.py'))
        self.assertEqual(TOOL['REV'], apfs['REV'])
        self.assertEqual(len(self.files), 35)
        self.assertIn('const struct vfsops hfs_vfsops', self.files['hfs_vfsops.c'])
        for name in ('vnode', 'spec', 'fifo'):
            self.assertIn(f'const struct vnodeopv_desc hfs_{name}op_opv_desc', self.files['hfs_vnops.c'])
        self.assertIn('error = hfs_flush(hfsmp, HFS_FLUSH_JOURNAL);', self.files['hfs_vfsops.c'])
        self.assertIn('retval = hfs_flush(hfsmp, HFS_FLUSH_FULL);', self.files['hfs_vfsops.c'])

    def test_target(self):
        env = dict(UNIXNU_IPSW_BUILD='24A446', UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0')
        record = {'arguments': ['--target=arm64e-apple-ios27.0']}
        with patch.dict(os.environ, env):
            TOOL['validate_target'](record)
            with self.assertRaises(ValueError):
                TOOL['validate_target']({'arguments': ['--target=arm64-apple-ios27.0']})
            for key in env:
                with patch.dict(os.environ, {key: 'wrong'}), self.assertRaises(ValueError):
                    TOOL['validate_target'](record)

    @unittest.skipUnless(HOST_CC and sys.platform == 'linux', 'requires a Linux C host')
    def test_shadow_budget(self):
        self.assertFalse(any('nx769j_hfs_shadow_budget' in f for f in self.files.values()))
        sources = TOOL['stage'](REPO, DEVICE, self.work / 'shadow', shadow=True, bv4=True)
        files = {p.name: p.read_text(encoding='latin-1') for p in sources}
        self.assertEqual(files['hfs_vfsops.c'].count('nx769j_hfs_available(hfsmp)'), 2)
        self.assertEqual(files['hfs_vfsops.c'].count('hfs_freeblks(hfsmp, 0)'), 2)
        readwrite = function(files['hfs_readwrite.c'], 'int\nhfs_vnop_write(')
        self.assertLess(readwrite.index('uio_setoffset(uio, fp->ff_size)'),
                        readwrite.index('nx769j_hfs_check_write('))
        self.assertLess(readwrite.index('nx769j_hfs_check_write('),
                        readwrite.index('writelimit = offset + resid'))
        utils = files['hfs_vfsutils.c']
        for name in ('FileExtentMapping.c', 'VolumeAllocation.c', 'hfs_journal.c'):
            self.assertEqual(files[name], self.files[name])
        self.assertEqual(function(utils, 'u_int32_t\nhfs_freeblks('),
                         function(self.files['hfs_vfsutils.c'], 'u_int32_t\nhfs_freeblks('))
        self.run_fixture('shadow-budget', '\n'.join([
            BUDGET_MOCK,
            function(utils, 'static bool\nnx769j_hfs_remaining('),
            function(utils, 'uint32_t\nnx769j_hfs_available('),
            function(utils, 'int\nnx769j_hfs_check_write('),
            BUDGET_CASES]))

    @unittest.skipUnless(HOST_CC and sys.platform == 'linux', 'requires a Linux C host')
    def test_sync_faults(self):
        journal = self.files['hfs_journal.c']
        vnode = self.files['hfs_vnops.c']
        start = vnode.index('\t\tif (!fsync_default) {', vnode.index('\nhfs_fsync('))
        branch = vnode[start:vnode.index('\n\t\t}', start) + 4]
        code = '\n'.join([
            MOCK,
            function(journal, 'static int\nwrite_journal_header('),
            function(journal, 'int\njournal_flush('),
            function(self.files['hfs_vfsutils.c'], 'errno_t hfs_flush('),
            'static int fullsync(struct hfsmount *hfsmp, int fsyncmode, int retval) {',
            'int fsync_default = 0;', branch, 'return retval;\n}', CASES])
        self.run_fixture('faults', code)

    @unittest.skipUnless(HOST_CC and sys.platform == 'linux', 'requires a Linux C host')
    def test_fsync_first_error(self):
        self.run_fixture('fsync', '\n'.join([
            FILE_MOCK,
            function(self.files['hfs_readwrite.c'], 'errno_t hfs_flush_invalid_ranges('),
            function(self.files['hfs_vnops.c'], 'int\nhfs_fsync('),
            FILE_CASES]))

    def run_fixture(self, name, code):
        source = self.work / (name + '.c')
        binary = self.work / name
        source.write_text(code)
        subprocess.run([HOST_CC, '-std=gnu11', '-Wall', '-Werror', '-fsanitize=address,undefined',
                        '-fno-sanitize-recover=all', '-no-pie', source, '-o', binary],
                       env=dict(os.environ, PATH=os.defpath), check=True)
        subprocess.run([binary], check=True)


BUDGET_MOCK = r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdbool.h>
#include <sys/types.h>
#define NODEV ((dev_t)-1)
#define MIN(a,b) ((a)<(b)?(a):(b))
struct hfsmount {
    dev_t hfs_raw_dev;
    uint32_t blockSize, loanedBlocks, lockedBlocks;
};
static int32_t budget;
static uint32_t avail;
static dev_t nx769j_resident_device(unsigned i) { assert(i==2); return i; }
static int32_t nx769j_hfs_shadow_budget(void) { return budget; }
static uint32_t hfs_freeblks(struct hfsmount *mp, int reserve) { assert(mp && reserve); return avail; }
'''

BUDGET_CASES = r'''
int main(void) {
    struct hfsmount h = {.hfs_raw_dev=2, .blockSize=4096, .loanedBlocks=2, .lockedBlocks=1};
    avail = 392263;
    budget = 5;
    assert(nx769j_hfs_available(&h) == 2);
    assert(!nx769j_hfs_check_write(&h,0,0,8192));
    assert(!nx769j_hfs_check_write(&h,4095,16384,4097));
    assert(nx769j_hfs_check_write(&h,1,0,8192) == ENOSPC);
    assert(nx769j_hfs_check_write(&h,8192,0,1) == ENOSPC);
    assert(nx769j_hfs_check_write(&h,INT64_MAX,0,1) == EFBIG);
    assert(nx769j_hfs_check_write(&h,0,0,-1) == EINVAL);
    avail = 1;
    assert(nx769j_hfs_available(&h) == 1);
    h.loanedBlocks = UINT32_MAX;
    assert(!nx769j_hfs_available(&h) && nx769j_hfs_check_write(&h,0,0,1) == ENOSPC);
    h.loanedBlocks = 0;
    budget = 0;
    assert(!nx769j_hfs_available(&h) && nx769j_hfs_check_write(&h,0,0,1) == ENOSPC);
    budget = -1;
    assert(!nx769j_hfs_available(&h) && nx769j_hfs_check_write(&h,0,0,1) == EIO);
    h.hfs_raw_dev = 3;
    assert(nx769j_hfs_available(&h)==1 && !nx769j_hfs_check_write(&h,0,0,8192));
    h.hfs_raw_dev = NODEV;
    assert(nx769j_hfs_available(&h)==1 && !nx769j_hfs_check_write(&h,0,0,8192));
    return 0;
}
'''

MOCK = r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/types.h>
typedef int boolean_t, errno_t, journal_flush_options_t, hfs_flush_mode_t, transaction;
typedef struct { int options; } dk_synchronize_t;
struct header { uint32_t sequence_num, checksum, jhdr_size; };
typedef struct {
    int flags, last_flush_err, jdev, fsdev, flushing, asyncIO, flush_aborted, owner;
    uint32_t flush_counter;
    transaction *active_tr, *cur_tr;
    struct header *jhdr;
    const char *jdev_name;
} journal;
struct hfsmount { journal *jnl; int hfs_flags, hfs_devvp; };
enum { FALSE, TRUE, JOURNAL_INVALID=2, JOURNAL_DO_FUA_WRITES=4, JOURNAL_FEATURE_BARRIER=8,
       JOURNAL_FLUSHCACHE_ERR=16, JOURNAL_FLUSH_FULL=1, JOURNAL_WAIT_FOR_IO=2,
       DK_SYNCHRONIZE_OPTION_BARRIER=1, HFS_FEATURE_BARRIER=1, HFS_FLUSH_JOURNAL_META,
       HFS_FLUSH_JOURNAL, HFS_FLUSH_JOURNAL_BARRIER, HFS_FLUSH_FULL, HFS_FLUSH_CACHE,
       HFS_FLUSH_BARRIER, HFS_FSYNC_FULL };
static int rc[2], calls, writes, end_result, aborted, devices[2], options_seen[2];
static int sync_device(int dev, dk_synchronize_t *req) {
    assert(calls < 2);
    devices[calls] = dev;
    options_seen[calls] = req->options;
    return rc[calls++];
}
#define VNOP_IOCTL(dev, op, arg, mode, ctx) sync_device(dev, (dk_synchronize_t *)(arg))
#define calc_checksum(...) 1
#define do_journal_io(j, off, buf, len, op) ((void)(off), ++writes, (size_t)(len))
#define CHECK_JOURNAL(j) assert(j)
#define free_old_stuff(j) ((void)0)
#define KDBG(...) ((void)0)
#define current_thread() 1
#define journal_lock(j) ((void)0)
#define journal_unlock(j) ((void)0)
#define hfs_lock_global(...) ((void)0)
#define hfs_unlock_global(...) ((void)0)
#define hfs_metasync_all(j) 0
#define ISSET(x, f) ((x) & (f))
#define SET(x, f) ((x) |= (f))
#define wait_condition(j, c, name) ((j)->flush_aborted = aborted)
#define end_transaction(t, a, b, c, d, e) ((void)(t), end_result)
'''

CASES = r'''
int main(void) {
    struct header hdr = {.jhdr_size = 4096};
    journal j = {.jdev=1, .fsdev=1, .jhdr=&hdr, .jdev_name="mock"};
    struct hfsmount h = {.jnl=&j, .hfs_devvp=1};
    rc[0] = EIO;
    assert(write_journal_header(&j, 0, 11) == EIO);
    assert(calls == 1 && !writes && hdr.sequence_num == 0 && (j.flags & JOURNAL_INVALID));
    assert(journal_flush(&j, JOURNAL_FLUSH_FULL) == EIO);
    j.flags = calls = 0;
    rc[0] = ENXIO;
    assert(write_journal_header(&j, 1, 12) == ENXIO);
    assert(calls == 1 && writes == 1 && (j.flags & JOURNAL_INVALID));
    assert(journal_flush(&j, 0) == ENXIO);
    j.flags = JOURNAL_DO_FUA_WRITES;
    j.last_flush_err = calls = 0;
    assert(!write_journal_header(&j, 1, 13) && !calls && writes == 2);
    j.flags = 0;
    assert(fullsync(&h, HFS_FSYNC_FULL, 0) == ENXIO && calls == 1);
    calls = 0;
    assert(fullsync(&h, HFS_FSYNC_FULL, EBUSY) == EBUSY && calls == 1);
    j.fsdev = 2;
    for (int a=0; a<2; ++a) for (int b=0; b<2; ++b) {
        calls = 0;
        rc[0] = a ? ENXIO : 0;
        rc[1] = b ? EIO : 0;
        assert(fullsync(&h, HFS_FSYNC_FULL, 0) == (a ? ENXIO : rc[1]));
        assert(calls == 2 && devices[0] == 1 && devices[1] == 2);
        assert(!options_seen[0] && !options_seen[1]);
    }
    j.fsdev = 1;
    h.hfs_flags = HFS_FEATURE_BARRIER;
    calls = 0;
    transaction pending = 0;
    j.cur_tr = &pending;
    end_result = -1;
    assert(fullsync(&h, 0, 0) == EIO && calls == 1 && options_seen[0]);
    aborted = 1;
    assert(journal_flush(&j, JOURNAL_WAIT_FOR_IO) == EIO);
    aborted = 0;
    assert(journal_flush(&j, 0) == 0);
    return 0;
}
'''


FILE_MOCK = r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/queue.h>
#include <sys/time.h>
typedef int errno_t, hfs_fsync_mode_t, daddr64_t;
struct proc;
struct rl_entry { off_t rl_start, rl_end; TAILQ_ENTRY(rl_entry) rl_link; };
struct filefork {
    TAILQ_HEAD(, rl_entry) ff_invalidranges;
    int ff_unallocblocks, ff_size;
    void *fcbBTCBPtr;
};
typedef struct cnode {
    int c_flag, c_bsdflags, c_zftimeout, c_lockowner, c_truncatelockowner;
    int c_touch_acctime, c_touch_chgtime, c_touch_modtime, c_hint;
} cnode_t;
typedef struct filefork filefork_t;
struct hfsmount { void *jnl; };
typedef struct vnode { cnode_t c; filefork_t f; struct hfsmount h; } *vnode_t;
enum { FALSE, MNT_WAIT, MNT_DWAIT, IO_SYNC, HFS_SHARED_OWNER, HFS_EXCLUSIVE_LOCK,
       HFS_FSYNC=0, HFS_FSYNC_FULL, HFS_FSYNC_BARRIER, HFS_FLUSH_FULL,
       HFS_FLUSH_JOURNAL_BARRIER, HFS_FLUSH_CACHE, HFS_SHARED_LOCK=HFS_SHARED_OWNER,
       C_ALWAYS_ZEROFILL=1, C_ZFWANTSYNC=2, C_DELETED=4, C_NOEXISTS=8, UF_NODUMP=16 };
#define VTOC(v) (&(v)->c)
#define VTOF(v) (&(v)->f)
#define VTOHFS(v) (&(v)->h)
#define ISSET(x,f) ((x) & (f))
#define current_thread() HFS_EXCLUSIVE_LOCK
#define hfs_assert assert
#define hfs_malloc_data malloc
#define hfs_free_data(x,n) free(x)
#define hfs_lock(cp,mode,flags) do { assert(!(cp)->c_lockowner); (cp)->c_lockowner=(mode); } while (0)
#define hfs_lock_always(cp,mode) hfs_lock(cp,mode,0)
#define hfs_unlock(cp) do { assert((cp)->c_lockowner); (cp)->c_lockowner=0; } while (0)
#define hfs_lock_truncate(cp,mode,flags) ((cp)->c_truncatelockowner=(mode))
#define hfs_unlock_truncate(cp,flags) ((cp)->c_truncatelockowner=0)
#define vnode_isreg(v) 1
#define vnode_isdir(v) 0
#define vnode_islnk(v) 0
#define vnode_issystem(v) 0
#define vnode_isswap(v) 0
#define vnode_hasdirtyblks(v) 0
#define vnode_isrecycled(v) 0
#define always_do_fullfsync 0
#define BTFlushPath(...) ((void)0)
#define BTSetLastSync(...) ((void)0)
#define buf_flushdirtyblks(...) ((void)0)
#define microuptime(t) ((t)->tv_sec=2)
#define hfs_metasync(...) ((void)0)
#define hfs_metasync_all(...) 0
#define hfs_is_dirty(cp) 0
static int pushes, push_error[3], sync_flags[3], zero_error, updates, mock_update_error;
static int flushes, flush_mode, flush_error, cleared;
#define cluster_write(...) zero_error
#define hfs_update(...) (++updates, mock_update_error)
#define hfs_flush(mp,mode) (++flushes, flush_mode=(mode), flush_error)
#define vnode_cleardirty(v) (++cleared)
static int cluster_push_err(vnode_t vp, int flags, void *callback, void *arg, int *err) {
    assert(!vp->c.c_lockowner && vp->c.c_truncatelockowner && !callback && !arg && pushes<3);
    sync_flags[pushes] = flags;
    *err = push_error[pushes++];
    return 7; /* A nonzero count is normal even on success. */
}
'''


FILE_CASES = r'''
static int run(int mode, int wait, int count) {
    struct vnode vp = {.c={.c_lockowner=current_thread(), .c_zftimeout=1}, .h={.jnl=&vp}};
    struct rl_entry ranges[257];
    TAILQ_INIT(&vp.f.ff_invalidranges);
    for (int i=0; i<count; ++i) {
        struct rl_entry *r=&ranges[i];
        r->rl_start = r->rl_end = i*2;
        TAILQ_INSERT_TAIL(&vp.f.ff_invalidranges, r, rl_link);
    }
    pushes = updates = flushes = cleared = 0;
    int error = hfs_fsync(&vp, wait, mode, NULL);
    assert(vp.c.c_lockowner == current_thread() && !vp.c.c_truncatelockowner);
    assert(updates == 1 && cleared == !error && flushes == (mode != HFS_FSYNC));
    if (flushes)
        assert(flush_mode == (mode == HFS_FSYNC_FULL ? HFS_FLUSH_FULL : HFS_FLUSH_JOURNAL_BARRIER));
    return error;
}
int main(void) {
    for (int mode=HFS_FSYNC; mode<=HFS_FSYNC_BARRIER; ++mode) {
        for (int mask=0; mask<32; ++mask) {
            push_error[0] = mask & 1 ? EIO : 0;
            zero_error = mask & 2 ? ENOSPC : 0;
            push_error[1] = mask & 4 ? ENXIO : 0;
            mock_update_error = mask & 8 ? EBUSY : 0;
            flush_error = mask & 16 ? EROFS : 0;
            int first = push_error[0] ?: zero_error ?: push_error[1] ?: mock_update_error ?:
                        (mode == HFS_FSYNC ? 0 : flush_error);
            assert(run(mode, MNT_WAIT, 1) == first);
            assert(pushes == 2 && sync_flags[0] == IO_SYNC && sync_flags[1] == IO_SYNC);
        }
    }
    push_error[0] = zero_error = 0;
    push_error[1] = ENOSPC;
    push_error[2] = EIO;
    assert(run(HFS_FSYNC_FULL, MNT_WAIT, 257) == ENOSPC);
    assert(pushes == 3 && sync_flags[0] == IO_SYNC && !sync_flags[1] && sync_flags[2] == IO_SYNC);
    push_error[0] = EIO;
    assert(run(HFS_FSYNC, MNT_DWAIT, 0) == EIO && pushes == 1 && sync_flags[0] == IO_SYNC);
    assert(run(HFS_FSYNC, 0, 0) == EIO && pushes == 1 && !sync_flags[0]);
    return 0;
}
'''


if __name__ == '__main__':
    unittest.main()
