"""Test bounded SpringBoard abort evidence without a phone."""
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest

SOURCE = runpy.run_path(str(Path(__file__).with_name('nx769j_poster_io.py')))
PRODUCTION = dict(NX769J_POSTER_IO='1', UNIXNU_IPSW_BUILD='24A446', UNIXNU_XNU_ARCH='arm64e',
                  UNIXNU_IOS_VERSION='27.0', XNU_RESIDENT_IO='1', NX769J_ORDERLY_EDL='1')

HOST = r'''
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <stdio.h>
#include <limits.h>
typedef struct process { const char *p_name; int pid, version; uint64_t identity; } *proc_t;
#define proc_uniqueid(p) ((p)->identity)
#define proc_pidversion(p) ((p)->version)
#define proc_getpid(p) ((p)->pid)
static uint64_t clock_ticks=1,thread=1;
#define mach_absolute_time() (++clock_ticks)
#define current_thread() thread
#define thread_tid(t) (t)
'''
TEST = r'''
int main(void) {
    struct process app={"SpringBoard",30,481,905};
    struct process other={"SomethingElse",30,481,905};
    nx_poster_io_note(NULL,SYS_mkdir,5);
    nx_poster_io_note(&other,SYS_mkdir,5);
    nx_poster_io_note(&app,SYS_fstatat,0);
    nx_poster_io_note(&app,SYS_mkdir,-2);
    nx_poster_io_note(&app,0xffff,1);
    assert(nx_poster_seq==0);
    nx_poster_seq=UINT_MAX-2;
    nx_poster_io_note(&app,SYS_mkdir,0);
    nx_poster_io_note(&app,SYS_openat,13);
    ++app.identity;
    nx_poster_io_note(&app,SYS_openat,7);
    --app.identity;
    ++app.version;
    nx_poster_io_note(&app,SYS_openat,8);
    --app.version;
    ++thread;
    nx_poster_io_note(&app,SYS_openat,9);
    --thread;
    const unsigned busy=nx_poster_seq%NX_POST_ROWS;
    nx_poster_io[busy].busy=1;
    nx_poster_io_note(&app,SYS_openat,10);
    assert(nx_poster_io[busy].busy);
    nx769j_poster_io_exit(&other);
    nx769j_poster_io_exit(&app);
    assert(nx_poster_io[busy].busy);
    nx_poster_io[busy].busy=0;
    ++app.version;
    for (unsigned i=0;i<260;++i)
        nx_poster_io_note(&app,SYS_faccessat,1+(int)(i%80));
    nx769j_poster_io_exit(&app);
    return 0;
}
'''


class PosterIo(unittest.TestCase):
    def test_profile(self):
        self.assertTrue(SOURCE['enabled'](PRODUCTION))
        self.assertFalse(SOURCE['enabled']({}))
        for key in PRODUCTION:
            with self.assertRaises(ValueError):
                SOURCE['enabled'](dict(PRODUCTION, **{key: 'other'}))

    def test_header(self):
        cc = os.getenv('CC') or shutil.which('cc')
        if not cc:
            self.skipTest('host C compiler required')
        header = SOURCE['HOOK'].read_text()
        self.assertNotRegex(header, r'uu_arg|copyin|copyout|vnode_|%s|%p|kalloc|IOLock')
        names = sorted(set(re.findall(r'SYS_\w+', header)))
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / 'poster'
            text = HOST + 'enum {' + ','.join(names) + '};\n' + header + '\n' + TEST
            subprocess.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-UNDEBUG',
                            *shlex.split(os.getenv('CFLAGS', '')), '-x', 'c', '-', '-o', exe],
                           input=text, check=True, text=True)
            rows = subprocess.check_output([exe], text=True, timeout=4).splitlines()
            self.assertEqual(len(rows), 16)
            self.assertIn('gen=481 n=0 sc=%d errno=13 ' % names.index('SYS_openat'), rows[0])
            self.assertIn('gen=481 n=1 sc=%d errno=0 ' % names.index('SYS_mkdir'), rows[1])
            self.assertIn('end pid=30 gen=481 rows=2 gaps=1 ', rows[2])
            for i in range(12):
                self.assertIn('gen=482 n=%d sc=%d errno=%d ' % (i, names.index('SYS_faccessat'), 20-i),
                              rows[i+3])
            self.assertIn('end pid=30 gen=482 rows=12 gaps=0 ', rows[-1])

    @unittest.skipUnless(os.getenv('TREE'), 'requires the resolved Resident tree')
    def test_staged_pair(self):
        base = Path(os.environ['TREE']) / '.cache/xnu-work'
        with tempfile.TemporaryDirectory() as td:
            for unit, (folder, _) in SOURCE['UNITS'].items():
                original = base / folder / (unit + '.c')
                private = SOURCE['stage'](original, Path(td))
                with self.assertRaises(ValueError):
                    SOURCE['transform'](private)
                src = private.read_text()
                if unit == 'systemcalls':
                    self.assertEqual(src.count('nx_poster_io_note(proc, code, error);'), 2)
                    self.assertEqual(src.count('nx769j_symbol_observe(proc, uthread, code, error);'), 2)
                else:
                    self.assertIn('ui == 1u && (rv & 0x7f) == 6', src)
                    self.assertLess(src.index('p != current_proc()', src.index('nx769j_boot_exit(proc_t')),
                                    src.index('nx769j_poster_io_exit(p);'))


if __name__ == '__main__':
    unittest.main()
