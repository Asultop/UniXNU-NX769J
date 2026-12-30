"""Replay the bounded updater exit hook and interleaved CPU1 console output."""
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ObserverText = runpy.run_path(str(ROOT / 'scripts/nx769j_cdc_boot.py'))['ObserverText']
UPDATER = b'spotlightknowledged.updater'

STUB = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#ifdef _WIN32
// The fixture uses Darwin's 32-bit signed process identifier.
#define pid_t int
#else
#include <pthread.h>
#endif
struct reason { unsigned osr_namespace; uint64_t osr_code; };
typedef struct reason *os_reason_t;
struct proc { int pid; bool shadow; char p_name[33]; os_reason_t p_exit_reason; };
typedef struct proc *proc_t;
struct backtrace_user_info { int btui_error; };
struct user64_dyld_all_image_infos {
    uint64_t infoArrayCount, infoArray, dyldImageLoadAddress, sharedCacheBaseAddress, sharedCacheSlide;
};
struct user64_dyld_image_info { uint64_t imageLoadAddress; };
static struct reason error = {2, 0x100000005ULL};
static _Thread_local proc_t self;
static proc_t initproc;
static int enabled=1, addr64=1, wrong_task, fail_copy;
#define proc_getpid(p) ((p)->pid)
#define proc_is_shadow(p) ((p)->shadow)
#define proc_task(p) 1
#define current_proc() self
#define current_task() (1 + wrong_task)
#define task_get_64bit_addr(t) addr64
#define task_get_all_image_info_addr(t) 4096
#define mach_absolute_time() 42
#define BTUINFO_INIT {0}
#define os_atomic_inc(p,m) __atomic_add_fetch(p,1,__ATOMIC_RELAXED)
#define os_atomic_or_orig(p,b,m) __atomic_fetch_or(p,b,__ATOMIC_RELAXED)
static int PE_parse_boot_argn(const char *key,int *flag,size_t n) {
    assert(!strcmp(key,"nx769j-cdc-early") && n==sizeof(*flag));
    *flag=enabled;
    return enabled>=0;
}
static unsigned backtrace_user(uintptr_t *pc,unsigned max,void *opaque,struct backtrace_user_info *bt) {
    assert(max==16 && opaque==NULL && !bt->btui_error);
    for(unsigned i=0;i<max;i++)pc[i]=0x1000+i;
    return max;
}
static int copyin(uint64_t address,void *out,size_t n) {
    if(fail_copy)return 14;
    if(address==4096){
        assert(n==sizeof(struct user64_dyld_all_image_infos));
        *(struct user64_dyld_all_image_infos*)out=(struct user64_dyld_all_image_infos){1,8192,2,3,4};
    }else{
        assert(address==8192 && n==sizeof(struct user64_dyld_image_info));
        *(struct user64_dyld_image_info*)out=(struct user64_dyld_image_info){1};
    }
    return 0;
}
"""
MAIN = r"""
#define NAME "spotlightknowledged.updater"
_Static_assert(sizeof(NAME)==28,"updater basename including NUL");
static void emit(int pid,const char *label,int rv,int shadow,int foreign) {
    struct proc p={.pid=pid,.shadow=shadow,.p_exit_reason=&error};
    assert(strlen(label)<sizeof(p.p_name));
    strcpy(p.p_name,label);
    self=foreign?NULL:&p;
    nx769j_boot_exit(&p,rv);
    self=NULL;
}
#ifndef _WIN32
static void *race(void *unused) {
    emit(236,NAME,5,0,0);
    return NULL;
}
#endif
int main(int argc,char **argv) {
    assert(argc==2);
    if(!strcmp(argv[1],"services")){
        enabled=1;
        for(int i=0;i<3;i++) {
            emit(109+i,"analyticsd",i?5:0,0,0);
            emit(47+i,"biomed",i?9:0,0,0);
            emit(87+i,"powerd",i?6:0,0,0);
        }
        emit(555,"analyticsd-helper",5,0,0);
        return 0;
    }
    if(!strcmp(argv[1],"normal")){
        for(enabled=-1;enabled<=0;enabled++)emit(236,NAME,5,0,0);
        enabled=1;
        emit(0,NAME,5,0,0);
        emit(1025,NAME,5,0,0);
        emit(236,NAME,5,1,0);
        emit(236,NAME,0,0,0);
        emit(237,"spotlightknowled",5,0,0);
        emit(238,"spotlightknowledged",5,0,0);
        emit(239,"spotlightknowledged.updater2",5,0,0);
        emit(236,NAME,5,0,0);
        emit(269,NAME,6,0,0);
        emit(551,"SpringBoard",5,0,0);
        emit(552,"SpringBoard",5,0,0);
        emit(553,"MercuryPosterExtension",5,0,0);
        emit(554,"MercuryPosterExtension",5,0,0);
        emit(555,"Preferences",0,0,0);
        return 0;
    }
#ifndef _WIN32
    if(!strcmp(argv[1],"race")){
        pthread_t threads[8];
        for(int i=0;i<8;i++)assert(!pthread_create(&threads[i],NULL,race,NULL));
        for(int i=0;i<8;i++)assert(!pthread_join(threads[i],NULL));
        return 0;
    }
#endif
    wrong_task=!strcmp(argv[1],"task");
    addr64=strcmp(argv[1],"32")!=0;
    fail_copy=!strcmp(argv[1],"copy");
    emit(1024,NAME,5,0,!strcmp(argv[1],"foreign"));
    return 0;
}
"""


class UpdaterExit(unittest.TestCase):
    def test_first_abnormal_exit(self):
        cc = os.environ.get('CC') or shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('host C compiler missing')
        patch = (ROOT / 'patches/xnu-12377/nx769j-boot-exit.patch').read_text(encoding='utf-8')
        code = '\n'.join(line[1:] for line in patch.splitlines() if line.startswith('+'))
        hook = code[code.index('static void\nnx769j_boot_exit('):].split('\n}\n#endif', 1)[0] + '\n}\n'
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)/'fixture.c'
            src.write_text(STUB + hook + MAIN)
            exe = Path(tmp)/'fixture.exe'
            thread = [] if os.name == 'nt' else ['-pthread']
            subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                            '-O2', *thread, *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG', src, '-o', exe],
                           check=True, timeout=30)
            def run(case):
                return subprocess.check_output([exe, case], timeout=15).replace(b'\r', b'')
            services = run('services')
            self.assertEqual(services.count(b'NX769J exit '), 3)
            for service in (b'analyticsd', b'biomed', b'powerd'):
                self.assertEqual(services.count(b'name=' + service + b' '), 1)
                self.assertEqual(services.count(service + b' frame '), 16)
                stream = ObserverText()
                stream.console(b'NX769J exit pid=301 name=' + service + b' status=0x5 reason=2/0x5\n')
                stream.console(b'NX769J ' + service + b' frame 1 pc=0x1004\n')
                self.assertEqual(len(stream.progress.events), 2)
                self.assertFalse(stream.progress.ui_pids)
                self.assertIsNone(stream.failure)
            output = run('normal')
            row = b'NX769J exit pid=236 name=' + UPDATER + b' status=0x5 reason=2/0x100000005\n'
            for log in [output] + ([run('race')] if thread else []):
                self.assertEqual(log.count(b'name=' + UPDATER), 1)
                self.assertIn(row, log)
                self.assertEqual(log.count(UPDATER + b' images err=0 main=0x1'), 1)
                self.assertEqual(log.count(UPDATER + b' frame '), 16)
            self.assertEqual(output.count(b'NX769J exit '), 6)
            for name in (b'SpringBoard', b'MercuryPosterExtension'):
                self.assertEqual(output.count(b'name=' + name), 2)
                self.assertEqual(output.count(name + b' images '), 1)
            self.assertNotIn(b'Preferences images', output)
            for case in ['task', '32', 'foreign']:
                self.assertEqual(run(case), row.replace(b'236', b'1024'))
            self.assertIn(UPDATER + b' images err=14 main=0x0', run('copy'))

    def test_updater_is_diagnostic_only(self):
        rows = [b'NX769J exit pid=236 name=' + UPDATER + b' status=0x5 reason=2/0x100000005',
                b'NX769J ' + UPDATER + b' images err=0 main=0x1 dyld=0x2 cache=0x3 slide=0x4 frames=16 bt_err=0',
                b'NX769J ' + UPDATER + b' frame 0 pc=0x1000',
                b'NX769J ' + UPDATER + b' frame 15 pc=0x100f']
        data = b''.join(b'[  234.522533]: ' + row + b'\r\n' + row + b'\n' for row in rows)
        data = data.replace(b'.updater', b'.upda\r\nNX769J WD ACK 12341234\r\nter')
        for width in (1, 37, 4096):
            stream = ObserverText()
            for i in range(0, len(data), width):
                stream.console(data[i:i+width])
            self.assertEqual(list(stream.progress.events.values()), [r.decode() for r in rows])
            for pid in (237, 269, 1024, 1025):
                stream.console(rows[0].replace(b'236', str(pid).encode()) + b'\n')
            stream.console(rows[2].replace(b'.updater', b'Xupdater') + b'\n')
            stream.console(rows[2].replace(b'frame 0', b'frame 16') + b'\n')
            stream.console(rows[0].replace(b'236', b'270').replace(b'.updater', b'.graph') + b'\n')
            self.assertEqual(len(stream.progress.events), len(rows)+3)
            self.assertFalse(stream.progress.ui_pids)
            self.assertIsNone(stream.progress.ui_loop)
            self.assertFalse(stream.progress.settings_events)
            self.assertIsNone(stream.failure)


if __name__ == '__main__':
    unittest.main()

