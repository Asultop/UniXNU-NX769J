"""Check one exclusive LaunchServices rename on a simulated HFSX volume."""
import os
from pathlib import Path
import runpy
import shlex
import subprocess
import tempfile
import unittest


SHADOW = runpy.run_path(str(Path(__file__).with_name('test_nx769j_ls_shadow.py')))
STORAGE = SHADOW['INC'].parent
CC = SHADOW['CC']
ARCHIVE = 'Nx769jLsArchive.inc'
ENABLED = ('-DNX769J_HFS_LS_ARCHIVE=1', '-DNX769J_HFS_PREBOOT=1')


def physical_vfs():
    """Keep the existing lookup/read contracts and add faults at persistence boundaries."""
    vfs = SHADOW['VFS']
    start = vfs.index('static int nx769j_hfs_shadow_active(')
    end = vfs.index('static void *kalloc_data(', start)
    vfs = vfs[:start] + MOUNT + vfs[end:]

    def change(old, new):
        nonlocal vfs
        if vfs.count(old) != 1:
            raise ValueError('Unexpected shadow VFS definition: ' + old)
        vfs = vfs.replace(old, new)

    change('static unsigned read_bytes;',
           'static unsigned read_bytes, passes, file_syncs, dir_syncs, saw_old, saw_saved;')
    change('if (renamed && IS("post-error")) return EIO;', r'''
    if (renamed && IS("post-error")) return EIO;
    if (parent==test_cache && renamed) {
        if (!strcmp(name,STORE)) ++saw_old;
        if (!strcmp(name,SAVED)) ++saw_saved;
    }
    if (file_syncs && !renamed && IS("pre-error")) return EIO;''')
    change('if (renamed && IS("post-identity") && node==test_store) node=different;', r'''
        if (node==test_store && ((renamed && IS("post-identity")) ||
            (!renamed && file_syncs && IS("pre-identity")))) node=different;''')
    change('if (IS("digest"))', '''if (IS("digest") || (renamed &&
        (IS("post-digest") || IS("flush-digest") || IS("close-flush-digest"))))''')
    change('if (IS("getattr"))', 'if (IS("getattr") || (renamed && IS("post-getattr")))')
    change('assert(op==UIO_READ', r'''
    if (off==0) {
        assert(!passes || read_bytes==nx_ls_original_size);
        ++passes;
        read_bytes=0;
    }
    assert(op==UIO_READ''')
    change('if (read_bytes && IS("io"))', 'if (read_bytes && (IS("io") || (renamed && IS("post-io"))))')
    change('*resid=IS("short")', '*resid=(IS("short") || (renamed && IS("post-short")))')
    return vfs


MOUNT = r'''
#define MNT_JOURNALED 0x800000
enum { F_FULLFSYNC=51 };
static int nx769j_hfs_physical_active(void) {
    ++checks;
    return !IS("inactive") && !(IS("offline") && read_bytes)
        && !(IS("lost-after-sync") && file_syncs) && !(IS("lost-after-move") && renamed);
}
#define vfs_isrdonly(m) ((m)!=1 || IS("read-only"))
#define vfs_flags(m) ((m)==1 && !IS("no-journal") ? MNT_JOURNALED : 0)
struct stat_info { const char *f_fstypename; };
static const struct stat_info *mock_statfs(int fs) {
    static const struct stat_info hfs={"hfs"}, apfs={"apfs"};
    return fs==1 && !IS("not-hfs") ? &hfs : &apfs;
}
#define vfs_statfs(m) mock_statfs(m)
'''


OPERATIONS = r'''
static int VNOP_IOCTL(vnode_t v, int cmd, void *data, int flags, vfs_context_t ctx) {
    assert(cmd==F_FULLFSYNC && !data && !flags && !ctx && v->refs && !opened);
    if (v==test_store) {
        assert(!renamed && !moves && !file_syncs && passes==1 && read_bytes==nx_ls_original_size);
        ++file_syncs;
        if (IS("appeared")) add(test_cache,SAVED,REG_NODE);
        if (IS("source-sync")) return ENOSPC;
    } else {
        assert(v==test_cache && renamed && file_syncs==1 && !dir_syncs);
        ++dir_syncs;
        if (IS("dir-sync") || IS("close-sync") || IS("flush-digest") ||
            IS("close-flush-digest")) return EIO;
    }
    return 0;
}

/* Model the native helper's exclusive rename and independent close status. */
static int nx769j_move_exclusive(proc_t p, user_addr_t scratch, vnode_t cache,
                                 const char *name, int *closed) {
    assert(p==1 && scratch==0x1234 && closed && !moves && !opened && file_syncs==1);
    assert(cache==test_cache && cache->refs && test_store->refs && test_store->parent==cache);
    assert(!strcmp(name,STORE) && !strcmp(test_store->name,STORE));
    assert(!dir_syncs && read_bytes==nx_ls_original_size && checks>=2);
    for (int i=0; i<node_count; ++i)
        assert(nodes[i].parent!=cache || strcmp(nodes[i].name,SAVED));
    ++moves;
    *closed=IS("close-file") || IS("close-sync") || IS("rename-close") ||
        IS("close-flush-digest") ? EBADF : 0;
    if (IS("collision")) return EEXIST;
    if (IS("rename") || IS("rename-close")) return EIO;
    test_store->name=SAVED;
    renamed=1;
    if (IS("reappeared")) add(cache,STORE,REG_NODE);
    return 0;
}

#include "Nx769jLsArchive.inc"

static void clean(void) {
    assert(!allocated && !opened);
    for (int i=0;i<node_count;++i) assert(!nodes[i].refs);
}
'''

CASES = r'''
    if (IS("not-root")) root->parent=different;
    if (IS("covered-root")) root->covered=1;
    if (IS("archive-exists")) add(test_cache,SAVED,REG_NODE);
    if (IS("saved-link")) add(test_cache,SAVED,LINK_NODE);
    if (IS("saved-only")) test_store->name=SAVED;
    const char *before=test_store->name;
    int error=nx769j_ls_archive(1,0x1234,root);
    clean();
    assert((error==0)==IS("success"));
    if (IS("missing") || IS("saved-only")) assert(error==ENOENT);
    if (IS("archive-exists") || IS("appeared") || IS("reappeared")) assert(error==EEXIST);
    if (IS("pre-identity") || IS("post-identity")) assert(error==ESTALE);
    if (IS("oom") || IS("oom-buffer")) assert(error==ENOMEM);
    if (IS("io") || IS("short") || IS("getattr") || IS("rename") || IS("post-error") ||
        IS("pre-error") || IS("post-io") || IS("post-short") || IS("dir-sync") || IS("rename-close") ||
        IS("late-io") || IS("no-progress") || IS("open-dir") || IS("close-dir") ||
        IS("post-getattr") || IS("flush-digest") || IS("lost-after-move")) assert(error==EIO);
    if (IS("digest") || IS("post-digest")) assert(error==EAUTH);
    if (IS("collision")) assert(error==EEXIST);
    if (IS("source-sync")) assert(error==ENOSPC);
    if (IS("close-file") || IS("close-sync") || IS("close-flush-digest")) assert(error==EBADF);
    if (IS("limit")) assert(error==E2BIG);
    const int moved=IS("success") || IS("post-identity") || IS("post-error") || IS("close-file") ||
        IS("post-io") || IS("post-short") || IS("post-digest") || IS("close-sync") ||
        IS("dir-sync") || IS("reappeared") || IS("post-getattr") || IS("lost-after-move") ||
        IS("flush-digest") || IS("close-flush-digest");
    assert(renamed==moved && moves==(moved || IS("rename") || IS("rename-close") || IS("collision")));
    assert(dir_syncs==(unsigned)moved && file_syncs<=1);
    assert(!strcmp(test_store->name,moved ? SAVED : before));
    assert(!strcmp(copy->name,COPY) && copy->parent==test_cache);
    if (IS("inactive") || IS("no-journal") || IS("read-only") || IS("not-hfs") ||
        IS("not-root") || IS("covered-root")) assert(error==EROFS && !passes && !file_syncs);
    if (IS("lost-after-sync") || IS("offline")) assert(error==EROFS);
    if (IS("close-file") || IS("dir-sync") || IS("close-sync") || IS("close-flush-digest") ||
        IS("flush-digest") || IS("lost-after-move"))
        assert(passes==2 && read_bytes==nx_ls_original_size && saw_old && saw_saved);
    if (IS("success")) {
        assert(passes==2 && read_bytes==nx_ls_original_size && saw_old && saw_saved);
        /* After a cold restart, neither an empty live slot nor a replacement
         * authorizes moving the same inode or overwriting the archive. */
        assert(nx769j_ls_archive(1,0x1234,root)==ENOENT);
        clean();
        vnode_t replacement=add(test_cache,STORE,REG_NODE);
        error=nx769j_ls_archive(1,0x1234,root);
        assert(error==EEXIST || error==ESTALE);
        clean();
        assert(!strcmp(copy->name,COPY) && !strcmp(replacement->name,STORE) &&
               !strcmp(test_store->name,SAVED) && moves==1 && file_syncs==1 && dir_syncs==1);
    }
    return 0;
}
'''


@unittest.skipUnless(CC, 'Requires a host C compiler')
class ArchiveLaunchServices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.work = Path(tmp.name)
        cls.exe = cls.work / 'archive.exe'
        (cls.work / 'Nx769jLsRecovery.h').write_text(SHADOW['RECOVERY'], encoding='utf-8')
        for name in (ARCHIVE, 'Nx769jLsStore.inc'):
            (cls.work / name).write_bytes((STORAGE / name).read_bytes())
        cases = SHADOW['CASES']
        setup = cases[cases.index('int main('):cases.index('    int error=nx769j_ls_shadow_rebuild(')]
        source = physical_vfs() + SHADOW['runtime_helpers']() + OPERATIONS + setup + CASES
        (cls.work / 'archive.c').write_text(source, encoding='utf-8')
        subprocess.run([CC, '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wshadow',
                        *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG',
                        *ENABLED, 'archive.c', '-o', cls.exe], cwd=cls.work, check=True)

    def cases(self, *names):
        for name in names:
            with self.subTest(case=name):
                result = subprocess.run([self.exe, name], cwd=self.work, capture_output=True,
                                        text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_exclusive_move_and_restart(self):
        self.cases('success', 'archive-exists', 'saved-only', 'saved-link', 'missing', 'appeared',
                   'version', 'collision', 'rename', 'rename-close', 'close-file', 'close-sync')

    def test_only_physical_journaled_hfs_root(self):
        self.cases('inactive', 'offline', 'lost-after-sync', 'not-root', 'covered-root',
                   'read-only', 'no-journal', 'not-hfs')

    def test_complete_unique_scan(self):
        self.cases('duplicate', 'other-store', 'same-cache', 'covered', 'foreign', 'late-io',
                   'no-progress', 'open-dir', 'close-dir', 'malformed', 'limit', 'oom', 'oom-buffer')

    def test_verified_single_original(self):
        self.cases('dirent-id', 'wrong-id', 'stale', 'getattr', 'link', 'uid', 'gid', 'mode',
                   'setuid', 'size', 'symlink', 'is-dir', 'digest', 'io', 'short')
        self.cases('unsupported-va_fileid', 'unsupported-va_nlink', 'unsupported-va_uid',
                   'unsupported-va_gid', 'unsupported-va_mode', 'unsupported-va_data_size')

    def test_sync_identity_and_post_move_content(self):
        self.cases('source-sync', 'dir-sync', 'pre-identity', 'pre-error', 'post-identity',
                   'post-error', 'post-io', 'post-short', 'post-digest', 'reappeared',
                   'post-getattr', 'flush-digest', 'close-flush-digest', 'lost-after-move')

    def test_physical_r281_slot(self):
        # Use the production move helper in addition to the sync fault model.
        # The first archive, the system store and the file ID must survive.
        flags = (*ENABLED, SHADOW['ALIAS'], SHADOW['SLOT'], '-DNX769J_APP_DIRECTORY=1',
                 '-DNX769J_COLD_SAFARI_INFO_ID=0x0fffffff000874fdULL')
        setup = SHADOW['CASES'].split('    int error=nx769j_ls_shadow_rebuild(')[0]
        setup = setup[setup.index('int main('):]
        rename = SHADOW['RENAME_VFS'].replace('#define vfs_isrdonly(m) ((m)!=1)', '')
        binding = SHADOW['move_helpers']().split('static int\nnx769j_ls_move(')[0]
        binding = binding[binding.index('static int\nnx769j_move_exclusive('):]
        vfs = physical_vfs().replace('!strcmp(name,SAVED)', '!strcmp(name,SLOT281)')
        vfs = vfs.replace('#define SAVED ', '#define SLOT281 ".nx769j-r281-" STORE\n#define SAVED ')
        source = vfs + SHADOW['runtime_helpers']() + rename + binding
        source += OPERATIONS.split('/* Model the native helper')[0].replace('test_cache,SAVED,', 'test_cache,SLOT281,')
        source += '\n#include "Nx769jLsArchive.inc"\n' + setup + r'''
    vnode_t first=add(test_cache,SAVED,REG_NODE);
    first->id=30721;
    if (IS("occupied")) add(test_cache,SLOT281,REG_NODE);
    int err=nx769j_ls_archive(1,0x1234,root);
    assert(!strcmp(nx_ls_saved,SLOT281));
    assert((err==0)==IS("success"));
    if (IS("success")) {
        assert(renamed && moves==1 && file_syncs==1 && dir_syncs==1 && passes==2);
        assert(saw_old && saw_saved && test_store->id==39172 && !strcmp(test_store->name,SLOT281));
        assert(nx769j_ls_archive(1,0x1234,root)==ENOENT);
        vnode_t live=add(test_cache,STORE,REG_NODE);
        live->id=40000;
        assert(nx769j_ls_archive(1,0x1234,root)==ESTALE && !strcmp(live->name,STORE));
    } else {
        assert(!renamed && !moves && !strcmp(test_store->name,STORE));
    }
    assert(first->id==30721 && !strcmp(first->name,SAVED) && first->parent==test_cache);
    assert(!strcmp(copy->name,COPY) && copy->parent==test_cache);
    assert(!allocated && !opened && !fd_open && !held);
    for (int i=0;i<node_count;i++) assert(!nodes[i].refs);
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            (work / 'Nx769jLsRecovery.h').write_text(SHADOW['RECOVERY'].replace('901;', '39172;'))
            (work / 'physical.c').write_text(source)
            binary = work / 'second.exe'
            subprocess.run([CC, '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wshadow',
                            *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG', *flags,
                            '-I', '.', '-I', str(STORAGE), 'physical.c', '-o', binary], cwd=work, check=True)
            for name in ('success', 'occupied', 'appeared', 'wrong-parent', 'wrong-id', 'digest',
                         'source-sync', 'lost-after-sync', 'no-journal', 'read-only', 'inactive'):
                with self.subTest(name=name):
                    subprocess.run([binary, name], cwd=work, check=True, timeout=10)
            for missing in flags[1:]:
                with self.subTest(missing=missing):
                    result = subprocess.run([CC, '-E', '-x', 'c', *(f for f in flags if f != missing),
                                             '-I', '.', '-I', str(STORAGE), 'physical.c'],
                                            cwd=work, capture_output=True)
                    self.assertNotEqual(result.returncode, 0)

    def test_reject_incompatible_builds(self):
        invalid = [(), ENABLED[:1], ENABLED[1:], ('-DNX769J_HFS_LS_ARCHIVE=0', ENABLED[1]),
                   (ENABLED[0], '-DNX769J_HFS_PREBOOT=0')]
        invalid.extend((*ENABLED, '-DNX769J_HFS_' + guard + '=1')
                       for guard in ('SHADOW', 'LS_REBUILD', 'SESSION_TRIAL', 'PERSONA_ARCHIVE'))
        for flags in invalid:
            with self.subTest(flags=flags):
                result = subprocess.run([CC, '-E', '-x', 'c', *flags, ARCHIVE],
                                        cwd=self.work, capture_output=True)
                self.assertNotEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main()
