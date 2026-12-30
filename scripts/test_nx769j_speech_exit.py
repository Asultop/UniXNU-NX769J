"""Apply the speech diagnostic patch to the existing exit hook and replay CDC."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

if __package__:
    from . import test_nx769j_updater_exit as updater
else:
    import test_nx769j_updater_exit as updater


PATCH = updater.ROOT / 'patches/xnu-12377/nx769j-resident-speech-exit.patch'
SOURCE = Path('bsd/kern/kern_exit.c')
NAMES = (b'MauiAUSP', b'MacinTalkAUSP', b'KonaSynthesizer', b'SiriAUSP')
PIDS = (235, 236, 233, 229)

MAIN = r"""
#undef main
static const char *names[]={"MauiAUSP","MacinTalkAUSP","KonaSynthesizer","SiriAUSP"};
static const int pids[]={235,236,233,229};
static void all(int status) {
    for(unsigned i=0;i<4;i++) emit(pids[i],names[i],status,0,0);
}
#ifndef _WIN32
static void *contend(void *unused) { all(5); return NULL; }
#endif
int main(int argc,char **argv) {
    assert(argc==2);
    if(!strcmp(argv[1],"speech")) {
        for(enabled=-1;enabled<=0;enabled++) all(9);
        enabled=1;
        for(unsigned i=0;i<4;i++) {
            emit(0,names[i],9,0,0);
            emit(1025,names[i],9,0,0);
            emit(pids[i],names[i],9,1,0);
            emit(47,names[i],0,0,0);
        }
        emit(300,"MauiAUSP.helper",5,0,0);
        emit(301,"MacinTalkAUS",5,0,0);
        emit(302,"KonaSynthesizer2",5,0,0);
        emit(303,"siriausp",5,0,0);
        all(0);
        all(5);
        for(unsigned i=0;i<4;i++) emit(600+i,names[i],6,0,0);
        return 0;
    }
#ifndef _WIN32
    if(!strcmp(argv[1],"speech-race")) {
        pthread_t t[8];
        for(unsigned i=0;i<8;i++) assert(!pthread_create(&t[i],NULL,contend,NULL));
        for(unsigned i=0;i<8;i++) assert(!pthread_join(t[i],NULL));
        return 0;
    }
#endif
    if(!strcmp(argv[1],"speech-task")) {
        wrong_task=1;
        all(5);
        return 0;
    }
    if(!strcmp(argv[1],"speech-copy")) {
        fail_copy=1;
        all(5);
        return 0;
    }
    if(!strcmp(argv[1],"combined")) {
        all(5);
        argv[1]="normal";
        assert(!updater_main(argc,argv));
        argv[1]="services";
        return updater_main(argc,argv);
    }
    return updater_main(argc,argv);
}
"""


def exit_line(name, pid):
    return b'NX769J exit pid=%d name=%s status=0x5 reason=2/0x100000005' % (pid, name)


def hook(folder):
    original = PATCH.with_name('nx769j-boot-exit.patch').read_text()
    added = '\n'.join(line[1:] for line in original.splitlines() if line.startswith('+'))
    start = added.index('static void\nnx769j_boot_exit(')
    before = added[start:added.index('\n}\n#endif', start) + 3]
    path = folder / SOURCE
    path.parent.mkdir(parents=True)
    path.write_bytes(before.encode())
    # A parent checkout of TEMP makes Git silently skip paths outside its prefix.
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(folder.parent))
    subprocess.run(['git', 'apply', '--whitespace=error', PATCH], cwd=folder, env=env, check=True)
    after = path.read_text()
    if after == before:
        raise AssertionError('speech patch was not applied to the exit hook')
    return before, after


class SpeechExit(unittest.TestCase):
    def test_scope(self):
        series = PATCH.with_name('series').read_text().splitlines()
        self.assertEqual(series.count(PATCH.name), 1)
        self.assertLess(series.index('nx769j-boot-exit.patch'), series.index(PATCH.name))
        self.assertEqual([s for s in PATCH.read_text().splitlines() if s.startswith('diff --git ')],
                         ['diff --git a/bsd/kern/kern_exit.c b/bsd/kern/kern_exit.c'])
        with tempfile.TemporaryDirectory() as tmp:
            before, after = hook(Path(tmp))
        # Keep the original controls, capture fields, count limit and reporting.
        for token, index in (('enum { updater', 0), ('if (pid > 64 && !ui)', 1)):
            self.assertEqual(before.split(token)[index], after.split(token)[index])

    def test_hook(self):
        cc = os.getenv('CC') or shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('host C compiler missing')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            thread = [] if os.name == 'nt' else ['-pthread']
            for index, body in enumerate(hook(folder)):
                exe = folder / f'fixture{index}.exe'
                src = folder / f'fixture{index}.c'
                src.write_text(updater.STUB + body + '\n#define main updater_main\n' + updater.MAIN + MAIN)
                subprocess.run([cc, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                                '-Wno-unused-parameter', *thread, *shlex.split(os.getenv('CFLAGS', '')),
                                '-UNDEBUG', src, '-o', exe], check=True, timeout=30)

            def run(case, index=1):
                return subprocess.check_output([folder / f'fixture{index}.exe', case], timeout=15).splitlines()

            for control in ('normal', 'services', '32', 'foreign', 'task', 'copy'):
                self.assertEqual(run(control), run(control, 0))
            self.assertFalse(run('speech-race', 0) if thread else run('speech-task', 0))
            actual = run('speech')
            self.assertEqual(len(actual), 4 * 18)
            self.assertEqual(run('combined'), actual + run('normal', 0) + run('services', 0))
            for name, pid in zip(NAMES, PIDS):
                self.assertEqual(actual.count(exit_line(name, pid)), 1)
                self.assertEqual(sum(b'NX769J ' + name + b' images err=0' in row for row in actual), 1)
                for i in range(16):
                    self.assertIn(b'NX769J %s frame %d pc=0x%x' % (name, i, 0x1000+i), actual)
            self.assertEqual(run('speech-task'), [exit_line(n, pid) for n, pid in zip(NAMES, PIDS)])
            self.assertEqual(sum(b'images err=14 main=0x0' in row for row in run('speech-copy')), 4)
            if thread:
                self.assertCountEqual(run('speech-race'), actual)

    def test_console(self):
        rows = []
        for name, pid in zip(NAMES, PIDS):
            rows.extend([exit_line(name, pid),
                         b'NX769J ' + name + b' images err=0 main=0x1 dyld=0x2 cache=0x3 slide=0x4 frames=16 bt_err=0',
                         b'NX769J ' + name + b' frame 0 pc=0x1000',
                         b'NX769J ' + name + b' frame 15 pc=0x100f'])
        data = b''.join(b'[  105.665770]: ' + row + b'\r\n' + row + b'\n' for row in rows)
        data = data.replace(b'AUSP', b'AU\r\nNX769J WD ACK 12341234\r\nSP')
        for width in (1, 37, 4096):
            stream = updater.ObserverText()
            for i in range(0, len(data), width):
                stream.console(data[i:i+width])
            self.assertEqual(list(stream.progress.events.values()), [r.decode() for r in rows])
            for name in NAMES:
                stream.console(exit_line(name, 1025) + b'\n')
                stream.console(exit_line(name + b'2', 301) + b'\n')
                stream.console(b'NX769J ' + name + b' frame 16 pc=0x1\n')
                stream.console(b'NX769J ' + name + b'2 frame 1 pc=0x1\n')
            self.assertEqual(len(stream.progress.events), len(rows))
            for pid in (501, 502, 1024):
                stream.console(exit_line(NAMES[0], pid) + b'\n')
            self.assertEqual(len(stream.progress.events), len(rows)+3)
            self.assertFalse(stream.progress.ui_pids)
            self.assertIsNone(stream.progress.ui_loop)
            self.assertFalse(stream.progress.settings_events)
            self.assertIsNone(stream.failure)


if __name__ == '__main__':
    unittest.main()
