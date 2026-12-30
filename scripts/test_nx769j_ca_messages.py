"""Check CA message timing isolation, late completions and private XNU recipes.

Set NX769J_XNU_WORK to the 24A446 prepared tree to test the actual overlay.
Set NX769J_CA_OBJECTS to a staged resident object directory to audit the object.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

if __package__:
    from . import nx769j_ca_messages as ca
else:
    import nx769j_ca_messages as ca


BUILD = runpy.run_path(str(Path(__file__).with_name('build-nx769j-resident-objects.py')))
ENV = dict(UNIXNU_IPSW_BUILD='24A446', UNIXNU_XNU_ARCH='arm64e', UNIXNU_IOS_VERSION='27.0',
           XNU_RESIDENT_IO='1', NX769J_METAL_PROFILE='mainline', NX769J_GPU_RUNNABLE='1',
           NX769J_CA_MESSAGES='1')
XNU = os.environ.get('NX769J_XNU_WORK')
OBJECTS = os.environ.get('NX769J_CA_OBJECTS')
CC = os.environ.get('CC') or shutil.which('clang') or shutil.which('gcc')

HARNESS = r"""
#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define NX_CA_TEST 1
#ifndef __clang__
// The product uses Clang atomic extrema. GCC lacks these two builtins.
static void extrema(uint32_t *p, uint32_t v, bool min) {
    uint32_t old=__atomic_load_n(p,__ATOMIC_RELAXED);
    while ((min?v<old:v>old) && !__atomic_compare_exchange_n(p,&old,v,1,
            __ATOMIC_RELAXED,__ATOMIC_RELAXED)) {}
}
#define __atomic_fetch_min(p,v,o) extrema(p,v,true)
#define __atomic_fetch_max(p,v,o) extrema(p,v,false)
#endif
#define MACH_MSG_SUCCESS 0
typedef int32_t mach_msg_id_t;
typedef uint32_t mach_msg_return_t;
static _Thread_local const char *actor;
static _Thread_local uint64_t stamp, task;
static _Thread_local unsigned queries, presenter;
static unsigned gesture;
static char output[40000];
static size_t used;
static uint64_t mach_absolute_time(void){return ++stamp;}
static void absolutetime_to_nanoseconds(uint64_t t,uint64_t *v){*v=t*625/12;}
static void *current_task(void){queries++;return (void *)actor;}
static void *get_bsdtask_info(void *t){return t;}
static uint64_t get_task_uniqueid(void *p){assert(p);return task;}
static const char *proc_name_address(void *p){return p;}
static bool nx769j_is_current_presenter(void){return presenter;}
static uint32_t nx769j_ui_trace_active(void){return gesture;}
static int record(const char *fmt,...) {
    va_list ap;
    va_start(ap,fmt);
    int n=vsnprintf(output+used,sizeof(output)-used,fmt,ap);
    va_end(ap);
    assert(n>0 && n<480 && (size_t)n<sizeof(output)-used);
    used+=(size_t)n;
    return n;
}
#define printf record
#include "Nx769jCaMessages.inc"
#undef printf
static void open_window(uint64_t t){
    used=0;output[0]=0;stamp=t;
    nx769j_ca_open(t,gesture);
    assert(nx_ca.token==t && !nx_ca.pending && !nx_ca.writers);
}
static void event(unsigned rx,unsigned rc){
    struct nx_ca_span s=nx_ca_begin(40002,rx);
    assert(s.token);
    nx_ca_end(s,rx,rc);
}
static void change_window(void){
    assert(nx_ca.pending==1 && !nx_ca.writers);
    nx769j_ca_close(800,gesture,890);
    assert(strstr(output,"reject=1"));
    open_window(900);
}
static void *publish(void *p){
    unsigned i=(unsigned)(uintptr_t)p;
    actor=i%2?"backboardd":"SpringBoard"; presenter=1;
    task=i%2?666600:888800;stamp=20000+i*100;
    for(unsigned j=0;j<8;++j)event(i%2,0);
    return NULL;
}
int main(void){
    actor="SpringBoard";task=888800;gesture=9;
    assert(!nx_ca_begin(40002,0).token && !queries);
    nx769j_ca_open(99,8);assert(!nx_ca.token);
    open_window(100);
    for(int i=-1;i<=40001;++i)assert(!nx_ca_begin(i,0).token);
    assert(!nx_ca_begin(40006,0).token && !queries);
    assert(!nx_ca_begin(40002,1).token);
    actor="SpringBoardExtra";assert(!nx_ca_begin(40003,0).token);
    actor=NULL;assert(!nx_ca_begin(40003,0).token);
    actor="backboardd";assert(!nx_ca_begin(40005,1).token);
    presenter=1;task=666600;event(1,0);
    actor="SpringBoard";task=888800;
    for(int i=40002;i<=40005;++i){
        struct nx_ca_span e=nx_ca_begin(i,0);
        assert(e.token && nx_ca.pending==1 && !nx_ca.writers);
        nx_ca_end(e,0,0);
        stamp+=5;
    }
    event(0,0);
    assert(!used && !nx_ca.pending && !nx_ca.writers);
    nx769j_ca_close(100,gesture,180);
    assert(strstr(output,"n=5/1 failed=0/0 valid=1") && strstr(output,"p=0 h=1 n=2 burst=2"));
    assert(!strstr(output,"SpringBoard") && !strstr(output,"backboardd"));
    assert(!strstr(output,"888800") && !strstr(output,"666600") && !strstr(output,"987654"));
    open_window(200);
    event(0,1);assert(!nx_ca.pending && !nx_ca.writers);
    nx769j_ca_close(200,gesture,290);
    assert(strstr(output,"failed=1/0 valid=0") && !strstr(output,"CAH"));
    open_window(300);
    struct nx_ca_span stale=nx_ca_begin(40004,0);
    nx769j_ca_close(300,gesture,390);assert(strstr(output,"reject=1"));
    nx769j_ca_open(300,gesture);assert(!nx_ca.token);
    open_window(400);event(0,0);
    nx_ca_end(stale,0,0);
    assert(!nx_ca.pending && !nx_ca.writers);
    nx769j_ca_close(400,gesture,490);assert(strstr(output,"n=1/0 failed=0/0 valid=1"));
    open_window(500);event(0,0);
    task++;assert(!nx_ca_begin(40002,0).token);
    nx769j_ca_close(500,gesture,590);assert(strstr(output,"failed=1/0 valid=0"));
    open_window(600);
    struct nx_ca_span e=nx_ca_begin(40002,0);
    gesture=0;nx_ca_end(e,0,0);nx769j_ca_close(600,9,690);
    assert(!nx_ca.pending && !nx_ca.writers && strstr(output,"reject=1"));
    gesture=10;open_window(800);
    struct nx_ca_span previous=nx_ca_begin(40002,0);
    change_window();nx_ca_end(previous,0,0);
    nx769j_ca_close(900,gesture,990);assert(strstr(output,"n=0/0 failed=0/0 valid=1"));
    open_window(1000);
    for(unsigned i=0;i<2694;++i)event(0,0);
    nx769j_ca_close(1000,gesture,19000);
    assert(strstr(output,"n=2694/0 failed=0/0 valid=1") && strstr(output,"burst=2694"));
    open_window(20000);
    pthread_t threads[16];
    for(uintptr_t i=0;i<16;++i)assert(!pthread_create(&threads[i],NULL,publish,(void *)i));
    for(unsigned i=0;i<16;++i)assert(!pthread_join(threads[i],NULL));
    assert(!used && !nx_ca.pending && !nx_ca.writers);
    nx769j_ca_close(20000,gesture,24000);
    assert(strstr(output,"n=64/64 failed=0/0 valid=1"));
    open_window(25000);
    for (unsigned i=0;i<=NX_CA_COUNT;++i)event(0,0);
    nx769j_ca_close(25000,gesture,500000);
    assert(strstr(output,"valid=0") && !strstr(output,"CAH"));
    const unsigned samples[][3]={{648697,2220,2230},{643633,2660,2668},
                                   {645388,2680,2694},{643259,2660,2665}};
    for (unsigned k=0;k<4;k++) {
        const uint64_t start=19200000ull*(k+1);
        const uint64_t duration=samples[k][0]*96/5;
        gesture=376008+k;
        open_window(start);
        for (unsigned side=0;side<2;side++) {
            actor=side?"backboardd":"SpringBoard";presenter=1;
            task=side?666600:888800;
            unsigned n=samples[k][1+side];
            for (unsigned i=0;i<n;i++) {
                stamp=start+(duration-10)*i/n;
                struct nx_ca_span s=nx_ca_begin(40002+(i%4),side);
                assert(s.token);nx_ca_end(s,side,0);
            }
        }
        nx769j_ca_close(start,gesture,start+duration);
        assert(used<1536 && strstr(output,"valid=1"));
        fputs(output,stdout);
    }
}
"""


class Messages(unittest.TestCase):
    def test_modes_and_scope(self):
        self.assertFalse(ca.enabled({}))
        self.assertFalse(ca.enabled(dict(ENV, NX769J_CA_MESSAGES='0')))
        for key in ENV:
            with self.subTest(key=key), self.assertRaises(ValueError):
                ca.enabled({**ENV, key: 'invalid'})
        for flag in ('0', '1'):
            env = dict(ENV, NX769J_PI_TIMING=flag)
            self.assertTrue(ca.enabled(env))
            self.assertEqual(BUILD['PI']['enabled'](env), flag == '1')
        self.assertNotIn('mach_msg', BUILD['UNITS'])
        self.assertEqual(sha256(ca.PATCH.read_bytes()).hexdigest(), ca.PATCH_SHA)
        self.assertEqual(ca.inputs()['source_sha256'], ca.STAGED)
        source = (ca.HEADERS/'Nx769jCaMessages.inc').read_text()
        ipc = source[source.index('nx_ca_begin('):source.index('nx_ca_us(')]
        for forbidden in ('printf(', 'thread_block(', 'lck_', 'kalloc', 'copyin(', 'copyout(', 'ipc_kmsg_'):
            self.assertNotIn(forbidden, ipc.replace('crosses ipc_kmsg_send', ''))

    @unittest.skipUnless(CC, 'requires a host C compiler and pthreads')
    def test_banks_and_late_returns(self):
        with TemporaryDirectory() as tmp:
            src, exe = Path(tmp)/'test.c', Path(tmp)/'test'
            src.write_text(HARNESS)
            subprocess.run([CC, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-pthread',
                            *shlex.split(os.environ.get('CFLAGS', '')), '-UNDEBUG', '-I', ca.HEADERS,
                            src, '-o', exe], timeout=30, check=True)
            data = subprocess.check_output([exe], timeout=10)
            self.assertEqual(data.count(b'NX769J CAB '), 4)
            self.assertEqual(data.count(b'NX769J CAH '), 16)
            if __package__:
                from .nx769j_display_ipc import decode_bins
            else:
                from nx769j_display_ipc import decode_bins
            for i, (ns, nr, duration) in enumerate(((2220, 2230, 648), (2660, 2668, 643),
                                                   (2680, 2694, 645), (2660, 2665, 643))):
                result = decode_bins(data, 376008+i, (i+1)*1000000, duration)
                self.assertEqual(result['counts'], [ns, nr])
                self.assertEqual(result['bins'], [163, 161, 162, 161][i])

    @unittest.skipUnless(XNU, 'set NX769J_XNU_WORK to the prepared 24A446 XNU')
    def test_xnu_contract_and_shadowing(self):
        xnu = Path(XNU).resolve()
        original = xnu/'osfmk/ipc/mach_msg.c'
        proc = (xnu/'bsd/kern/kern_proc.c').read_text()
        self.assertIn('const char *\nproc_name_address(void *p)', proc)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            src = ca.stage(original, folder)
            obj = folder/'mach_msg.o'
            ca.validate_source(original, src, obj)
            text = src.read_text()
            self.assertEqual(text.count('nx_ca_begin('), 2)
            self.assertEqual(text.count('nx_ca_end('), 2)
            self.assertLess(text.index('nx_ca_end(ca_send'), text.index('mr |= mach_msg_receive_pseudo'))
            self.assertEqual(sha256(original.read_bytes()).hexdigest(), ca.ORIGINAL)
            with self.assertRaises(FileExistsError):
                ca.stage(original, folder)
            for header in ca.INPUTS:
                wrong = folder/header
                wrong.write_text('unrelated')
                with self.assertRaisesRegex(ValueError, 'shadowed'):
                    ca.validate_source(original, src, obj)
                wrong.unlink()

    @unittest.skipUnless(OBJECTS, 'set NX769J_CA_OBJECTS to a private CA resident object directory')
    def test_actual_recipe_and_object(self):
        out = Path(OBJECTS).resolve()
        detail = json.loads((out/'mach_msg.json').read_text())
        recipe = Path(detail['cmd'][2])
        self.assertEqual(recipe, out/'mach_msg.c')
        tree = Path(os.environ['TREE']).resolve()
        info = dict(ca_messages=ca.inputs())
        BUILD['verify_ca_messages'](tree, out, info)
        with self.assertRaises(ValueError):
            BUILD['verify_ca_messages'](tree, out, dict(ca_messages={}))
        stock = tree/BUILD['OBJECT_ROOT']/'osfmk/DEVELOPMENT/mach_msg.o'
        with self.assertRaises(ValueError):
            ca.audit(stock, stock)
        record = json.loads(stock.with_name('mach_msg.o.json').read_text().strip().rstrip(','))
        with patch.dict(os.environ, ENV, clear=True):
            for enabled in ('0', '1'):
                with patch.dict(os.environ, NX769J_PI_TIMING=enabled):
                    self.assertEqual(BUILD['compile_command'](record, recipe, out/'mach_msg.o'), detail['cmd'])
            for extra in (['-DNX769J_CA_MESSAGES=0'], ['-D', 'NX_CA_TEST=1']):
                with self.assertRaises(ValueError):
                    BUILD['compile_command'](dict(record, arguments=record['arguments']+extra),
                                             recipe, out/'mach_msg.o')
            with patch.dict(os.environ, NX769J_CA_MESSAGES='0'), self.assertRaises(ValueError):
                BUILD['compile_command'](record, recipe, out/'mach_msg.o')


if __name__ == '__main__':
    unittest.main()
