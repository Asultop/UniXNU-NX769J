"""Run the actual Resident waitq and fatal formatting additions with a virtual timebase."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest


PATCH = Path(__file__).resolve().parents[1]/'patches/xnu-12377/nx769j-resident-irq-timeout.patch'
CC = os.getenv('CC') or shutil.which('gcc') or shutil.which('clang')


def harness():
    text = PATCH.read_text(encoding='utf-8')
    waitq, timeout = text.split('--- a/osfmk/kern/timeout.c\n')
    helpers, resume = waitq.split(' __mockable void\n')
    helpers = '\n'.join(s[1:] for s in helpers.splitlines() if s.startswith('+') and not s.startswith('+++'))
    # Two unchanged parameters are outside the second diff hunk.
    body = resume[resume.index(' \tspl_t spl = '):]
    body = '\n'.join(s[1:] for s in body.splitlines() if s.startswith((' ', '+')))
    fatal = timeout[timeout.index('+#if (DEVELOPMENT'):]
    fatal = '\n'.join(s[1:] for s in fatal.splitlines() if s.startswith((' ', '+')))
    return (STUB + helpers + '\n' + FATAL + fatal + '\n' + MOCK +
            '\nstatic void resume(unsigned waitq, thread_t thread, int result, unsigned flags) {\n'
            + body + '\n' + CASES)


STUB = r"""
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdarg.h>
#include <string.h>
#include <pthread.h>
typedef unsigned spl_t;
typedef struct {uint64_t start_mt;} kern_timeout_t;
typedef struct host_thread { unsigned state; struct {kern_timeout_t int_timeout;} machine; } *thread_t;
enum { TH_WAIT=1, TH_WAKING=2, WAITQ_HANDOFF=8, KERN_TIMEOUT_INTERRUPT=2 };
static _Thread_local struct {struct {kern_timeout_t int_timeout;} machine;} self;
static _Thread_local unsigned mock_cpu, held, masked, disabled, calls, stamps;
#define cpu_number() mock_cpu
#define current_thread() (&self)
static unsigned reports, racing;
static unsigned long long last_count[8];
static char line[256];
static void capture(const char *format, ...){
    assert(!masked && !held && !disabled);
    va_list ap;
    va_start(ap,format);
    int n=vsnprintf(line,sizeof(line),format,ap);
    va_end(ap);
    assert(n>0 && (size_t)n<sizeof(line));
    ++reports;
    unsigned owner;
    unsigned long long count,peak,a,b,c,d;
    int fields=sscanf(line,"NX769J WAITQ cpu=%u slow=%llu peak_ticks=%llu lock=%llu pri=%llu go=%llu unlock=%llu",
                      &owner,&count,&peak,&a,&b,&c,&d);
    assert(fields==7 && owner<8 && count>last_count[owner]);
    assert(a+b+c+d==peak && peak>=1920);
    if(racing)assert(a==count && b==owner && c==2000+count && d==7);
    last_count[owner]=count;
}
#define printf capture
"""

FATAL = r"""
#undef printf
static char message[640];
static unsigned backtrace(uintptr_t *pc, unsigned n, void *a, void *b){
    assert(n==8 && !a && !b);
    for(unsigned i=0;i<n;i++)pc[i]=0xa0+i;
    return n;
}
#define panic_plain(...) do { snprintf(message,sizeof(message),__VA_ARGS__); return; } while(0)
static void fatal(unsigned type,kern_timeout_t *to,unsigned long long start_mt,unsigned long long end_mt){
    const char *prefix="IRQ", *duration="681 us >= 625 us", *cpi=" end";
"""

MOCK = r"""
static uint64_t marks[4],start;
static int check_fatal;
static unsigned handoff;
static spl_t splsched(void){
    assert(!calls && disabled);
    calls=1;
    unsigned enabled=!masked;
    masked=1;
    if(enabled)self.machine.int_timeout.start_mt=start;
    return enabled;
}
static void thread_lock(thread_t th){assert(calls++==1 && !held && masked && th);held=1;}
static void maybe_adjust_thread_pri(thread_t th,unsigned flags,unsigned waitq){
    assert(held && masked && calls++==2 && th && waitq==4);(void)flags;
}
static void thread_go(thread_t th,int result,unsigned pass){
    assert(held && masked && calls++==3 && th && !result);handoff=pass;
}
static void thread_unlock(thread_t th){assert(held && masked && calls++==4 && th);held=0;}
static uint64_t ml_get_timebase(void){
    assert(masked && disabled && stamps<4 && calls==stamps+2);
    return marks[stamps++];
}
static void splx(spl_t before){
    assert(masked && disabled && !held && calls++==5);
#ifdef NX_WQ_TIMING
    if(check_fatal){
        uint64_t parts[4];
        kern_timeout_t foreign={start};
        kern_timeout_t *to=&self.machine.int_timeout;
        assert(before && !nx769j_waitq_panic(&foreign,start,14079,parts));
        assert(!nx769j_waitq_panic(to,start+1,14079,parts));
        assert(!nx769j_waitq_panic(to,start,marks[3]-1,parts));
        mock_cpu=1;
        assert(!nx769j_waitq_panic(to,start,14079,parts));
        mock_cpu=0;
        fatal(2,&foreign,start,14079);
        assert(!strcmp(message,"IRQ 681 us >= 625 us nx_irq[8]=a0,a1,a2,a3,a4,a5,a6,a7 (start: 1000, end: 14079) end"));
        fatal(2,to,start,14079);
        assert(!strcmp(message,"IRQ 681 us >= 625 us nx_irq[8]=a0,a1,a2,a3,a4,a5,a6,a7 nx_wq_ticks=100,7,12800,53 (start: 1000, end: 14079) end"));
        fatal(1,to,start,14079);
        assert(!strcmp(message,"IRQ 681 us >= 625 us (start: 1000, end: 14079) end"));
    }
#endif
    if(before)self.machine.int_timeout.start_mt=0;
    masked=!before;
}
static void enable_preemption(void){assert(!held && disabled && calls++==6);disabled=0;}
"""

CASES = r"""
static void exercise(unsigned outer,unsigned flags,unsigned expected){
    struct host_thread receiver={.state=3};
    calls=stamps=0;disabled=1;masked=!outer;
    resume(4,&receiver,0,flags);
    assert(held==0 && disabled==0 && masked==!outer && calls==7 && stamps==expected);
    assert(handoff==(flags&WAITQ_HANDOFF));
    masked=0;
}
#ifdef NX_WQ_TIMING
static unsigned done;
static void *write_samples(void *p){
    unsigned id=(unsigned)(uintptr_t)p;
    for(unsigned i=1;i<=30000;i++){
        struct nx_wq_marks s={1,1+i,1+i+id,1+i+id+2000+i,1+i+id+2000+i+7};
        nx_wq_accumulate(&nx_wq_slots[id],&s);
    }
    __atomic_fetch_add(&done,1,__ATOMIC_RELEASE);
    return NULL;
}
#endif
int main(void){
    start=1000;marks[0]=1100;marks[1]=1107;marks[2]=13907;marks[3]=13960;
#ifdef NX_WQ_TIMING
    nx769j_waitq_report();assert(!reports);
    self.machine.int_timeout.start_mt=start;
    exercise(0,0,0);
    assert(self.machine.int_timeout.start_mt==start);
    start=0;exercise(1,0,0);
    mock_cpu=8;start=1000;exercise(1,0,0);
    mock_cpu=0;check_fatal=1;exercise(1,0,4);check_fatal=0;
    uint64_t parts[4];
    assert(!nx769j_waitq_panic(&self.machine.int_timeout,start,14079,parts));
    nx769j_waitq_report();assert(reports==1);
    assert(!strcmp(line,"NX769J WAITQ cpu=0 slow=1 peak_ticks=12960 lock=100 pri=7 go=12800 unlock=53\n"));
    nx769j_waitq_report();assert(reports==1);
    marks[2]=2800;marks[3]=2919;exercise(1,8,4);
    marks[2]=1010;marks[3]=3100;exercise(1,0,4);
    marks[2]=2800;marks[3]=2920;exercise(1,0,4);
    nx769j_waitq_report();assert(reports==2);
    assert(!strcmp(line,"NX769J WAITQ cpu=0 slow=2 peak_ticks=12960 lock=100 pri=7 go=12800 unlock=53\n"));
    mock_cpu=1;exercise(1,0,4);nx769j_waitq_report();assert(reports==3 && last_count[1]==1);
    __atomic_store_n(&nx_wq_slots[1].seq,3,__ATOMIC_RELEASE);
    nx769j_waitq_report();assert(reports==3);
    __atomic_store_n(&nx_wq_slots[1].seq,2,__ATOMIC_RELEASE);
    racing=1;
    pthread_t writers[3];
    for(unsigned i=0;i<3;i++)assert(!pthread_create(&writers[i],NULL,write_samples,(void*)(uintptr_t)(i+2)));
    while(__atomic_load_n(&done,__ATOMIC_ACQUIRE)!=3)nx769j_waitq_report();
    for(unsigned i=0;i<3;i++)assert(!pthread_join(writers[i],NULL));
    nx769j_waitq_report();
    for(unsigned i=2;i<5;i++)assert(last_count[i]==30000);
#else
    exercise(1,0,0);
    exercise(0,8,0);
#if NX769J_RESIDENT_IO
    nx769j_waitq_report();
    assert(!reports);
#endif
    fatal(2,&self.machine.int_timeout,start,14079);
    assert(!strstr(message,"nx_wq_ticks"));
#endif
    return 0;
}
"""


class WakeTiming(unittest.TestCase):
    def test_only_diagnostics(self):
        patch = PATCH.read_text(encoding='utf-8')
        self.assertEqual(patch.count('--- a/'), 2)
        self.assertFalse(any(s.startswith('-') and not s.startswith('---') for s in patch.splitlines()))
        added = '\n'.join(s[1:] for s in patch.splitlines() if s.startswith('+'))
        for forbidden in ('ml_irq_debug_abandon', 'timeout_override', 'interrupt_masked_timeout',
                          'thread_lock(', 'thread_unlock(', 'thread_go(', 'kalloc', 'IOLock'):
            self.assertNotIn(forbidden, added)
        self.assertNotIn('%p', added)
        self.assertEqual(added.count('ml_get_timebase()'), 4)

    @unittest.skipUnless(CC, 'requires a C compiler')
    def test_outer_spl_phases_and_bounded_publication(self):
        variants = [(1, 1, 1, 1), (1, 0, 1, 1), (0, 1, 1, 1), (1, 1, 0, 1), (1, 1, 1, 0)]
        with tempfile.TemporaryDirectory() as work:
            source = Path(work)/'wake.c'
            source.write_text(harness(), encoding='ascii')
            exe = Path(work)/'wake.exe'
            for resident, dev, arm, hygiene in variants:
                with self.subTest(resident=resident, dev=dev, arm=arm, hygiene=hygiene):
                    flags = [f'-DNX769J_RESIDENT_IO={resident}', f'-DDEVELOPMENT={dev}',
                             f'-DSCHED_HYGIENE_DEBUG={hygiene}', '-DDEBUG=0']
                    if arm:
                        flags.append('-D__arm64__=1')
                    subprocess.run([CC, '-std=gnu11', '-pthread', '-Wall', '-Wextra', '-Werror',
                                    '-Wno-unused-parameter', '-Wno-unused-function', '-Wno-unused-variable',
                                    '-O2', *flags, source, '-o', exe], check=True)
                    subprocess.run([exe], timeout=15, check=True)


if __name__ == '__main__':
    unittest.main()
