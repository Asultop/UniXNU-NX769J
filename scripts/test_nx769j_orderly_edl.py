"""Replay the two actual EDL endpoints without a controller or a reboot."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
USB = ROOT / 'package/usb'

MODEL = r'''
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <setjmp.h>
#include "Nx769jEarlyConsole.h"
#include "Nx769jSwipe.h"
#include "Nx769jCdcWatchdog.h"
#include "Nx769jEdl.h"
static struct nx_early_console nx769j_cdc_mailbox;
static struct nx_early_console *m = &nx769j_cdc_mailbox;
static int counter, queued, started, reboots, current, rc, interrupted, busy, tails;
static unsigned state;
static uint64_t counter_hz=100, deadline, offered, orderly_token;
static unsigned kernel_watchdog, pending, cdc_heartbeat_running;
static struct nx_wd_line feed;
static struct nx_edl_input edl;
static struct nx_swipe_line swipe;
static char output[4096];
static jmp_buf halted;
typedef int thread_t;
typedef int wait_result_t;
static void (*worker)(void *,wait_result_t);
#define THREAD_NULL 0
#define KERN_SUCCESS 0
#define DWC3_TX_BYTES 8192
#define dev NULL
#define dwc3_queued(ptr) queued
#define dwc3_queue(ptr,text,n) ((void)0)
#define barrier(p) ((void)0)
#define early_publish(p) ((void)0)
#define observer_invalidate(p) ((void)0)
#define observer_active() (m->owner==NX_EARLY_OWNER)
#define thread_deallocate(t) assert(t==17)
#define thread_terminate(t) assert(t==17)
#define current_thread() current
static uint64_t counter_ticks(void) { return counter; }
static void emit(const char *s) { assert(strlen(output)+strlen(s)<sizeof(output));strcat(output,s); }
static void number(const char *s, uint64_t n) {
    char buf[17]={0}; nx_edl_hex(buf,n); emit(s); emit(buf);
}
static void orderly_tail(volatile struct nx_early_console *p) {
    assert(p==m && orderly_token && p->stop_ack==orderly_token && !pending);
    assert((p->stop_status & NX_STOP_QUIESCED) && !(p->stop_status & NX_STOP_FAILED));
    assert(!strstr(output,"EDL QUIESCED") && !tails++);
}
uint32_t nx769j_ufs_shutdown_state(void) { return state; }
int nx769j_driver_parked(void) { return 1; }
static int kernel_thread_start(void (*f)(void *,wait_result_t), void *arg, thread_t *t) {
    assert(!arg && !started++); *t=17; worker=f; return rc;
}
'''

CASES = r'''
int reboot_kernel(int how, char *message) {
    assert(!how && !message && !reboots++);
    current=18;
    nx769j_cdc_orderly_finish(0);
    assert(!m->stop_ack); // A competing reboot cannot complete it.
    current=17;
    if (interrupted) return 1;
    state|=NX_UFS_DRAIN_DONE|NX_UFS_DRAIN_OK|NX_UFS_IDLE;
    nx769j_cdc_orderly_finish(busy);
    abort();
}
static void reset(void) {
    memset(m,0,sizeof(*m));
    m->owner=NX_EARLY_OWNER; m->swipe_ready=NX_SWIPE_MAGIC;
    kernel_watchdog=cdc_heartbeat_running=1; counter=100; deadline=5000;
    current=queued=started=rc=interrupted=busy=reboots=pending=tails=0;
    orderly_token=nx_stop_token=nx_stop_thread=0;
    state=NX_UFS_ADMITTED|NX_UFS_HFSX|NX_UFS_SHADOW;
    worker=NULL; output[0]=0;
    edl=(struct nx_edl_input){0};swipe=(struct nx_swipe_line){0};
}
static void send_line(const char *s) { while (*s) input(m,*s++); }
#define PREP "NX769J EDL PREPARE\n"
#define STOP "NX769J EDL ORDERLY 0000000000000065\n"
#define GO "NX769J EDL GO 0000000000000065\n"
static void handshake(void) {
    nx_stop_poll(); assert(m->stop_ready==NX_STOP_MAGIC && !started);
    send_line(PREP STOP);
    assert(!pending && !started && m->stop_command==101 && orderly_token==101);
}
int main(void) {
    reset(); send_line(PREP STOP);
    assert(!pending && !m->stop_command && strstr(output,"UNAVAILABLE"));
    reset(); nx_stop_poll(); send_line(STOP); assert(!orderly_token);
    send_line(PREP); counter+=1500; send_line(STOP); assert(!orderly_token);
    reset(); nx_stop_poll(); send_line(PREP "NX769J EDL ORDERLY 0000000000000066\n");
    send_line(STOP); assert(!orderly_token);
    reset(); m->reached[31]=1; nx_stop_poll(); send_line(PREP STOP); assert(!orderly_token);
    reset(); handshake(); send_line(PREP GO); assert(pending); // emergency path stays independent
    for(unsigned i=0;i<8;i++) {
        reset();
        const unsigned faults[]={NX_UFS_TRANSFER_ERROR,NX_UFS_SYNC_ERROR,NX_UFS_HW_ERROR,
            NX_UFS_DRAIN_DONE,NX_UFS_SESSION_ERROR,NX_UFS_PHYSICAL,0,0};
        state|=faults[i]; if (i==6) state=5; if (i==7) state=3;
        nx_stop_poll(); assert(!m->stop_ready);
    }
    for(unsigned i=0;i<7;i++) {
        reset(); handshake();
        if(i==0) counter=1701;
        if(i==1) rc=1;
        if(i==2) state|=NX_UFS_SESSION_ERROR;
        if(i==3) m->stop_command=102;
        nx_stop_poll(); nx_stop_poll(); assert(!pending);
        if(i>3) {
            assert(started==1); current=17;
            if(i==4) interrupted=1;
            if(i==5) cdc_heartbeat_running=0;
            if(i==6) state|=NX_UFS_TRANSFER_ERROR;
            worker(NULL,0);
        }
        assert(m->stop_status==NX_STOP_FAILED && !m->stop_ready);
        orderly_poll(m); assert(!pending && !tails);
        if(i!=3) assert(strstr(output,"ORDERLY REFUSED"));
    }
    for (volatile int i=0;i<3;i++) {
        reset();
        if(i) state=NX_UFS_ADMITTED|NX_UFS_HFSX|NX_UFS_PHYSICAL;
        busy=(i==2);
        handshake(); nx_stop_poll(); assert(!pending && started==1);
        m->stop_ack=99; m->stop_status=NX_STOP_QUIESCED;
        orderly_poll(m); assert(!pending && !tails); m->stop_ack=0;
        current=17;
        if (!setjmp(halted)) { worker(NULL,0); abort(); }
        assert(reboots==1 && !pending && m->stop_ack==101);
        queued=DWC3_TX_BYTES; orderly_poll(m); assert(!pending && !tails);
        queued=0; orderly_poll(m); assert(pending && tails==1);
        orderly_poll(m); assert(pending && tails==1);
        assert(strstr(output,"NX769J EDL QUIESCED 0000000000000065 "));
        assert(!!(m->stop_status&NX_STOP_BUSY_BUFFERS)==busy);
        assert(m->stop_status & NX_STOP_GPU_PARKED);
        assert(strstr(output,"NX769J EDL REQUESTED"));
    }
    puts("PASS observer and XNU shutdown interleavings");
}
'''


class Orderly(unittest.TestCase):
    @unittest.skipUnless(shutil.which('cc'), 'requires a C compiler')
    def test_handshake(self):
        monitor = (ROOT / 'firmware/early-cdc/Observer.c').read_text()
        observer = monitor[monitor.index('static void publish_swipe('):monitor.index('static void hot_poll(')]
        observer = observer[:observer.rindex('#ifdef NX769J_DUAL_CDC')]
        client = (USB / 'Nx769jOrderlyEdl.inc').read_text()
        client = client.replace('for (;;) __asm__ volatile("wfe");', 'longjmp(halted,1);')
        client = client.replace('__asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));', 'hz=counter_hz;')
        source = '#include <stdlib.h>\n'+MODEL+observer+client+CASES
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'test'
            subprocess.run(['cc','-std=gnu11','-O2','-Wall','-Wextra','-Werror',
                            *shlex.split(os.environ.get('CFLAGS','')), '-I',USB,
                            '-DNX769J_DUAL_CDC=1','-DNX769J_OBSERVER_USB_STATUS=1',
                            USB/'Nx769jEdl.c','-x','c','-','-o',exe], input=source, text=True, check=True)
            subprocess.run([exe],check=True,timeout=4)

    def test_shutdown_hook(self):
        series = ROOT/'patches/xnu-12377'
        patch = series/'nx769j-resident-orderly-edl.patch'
        self.assertEqual((series/'series').read_text().splitlines().count(patch.name),1)
        self.assertIn('if (howto == 0)',patch.read_text())
        self.assertIn('nx769j_cdc_orderly_finish(nx_busy)', patch.read_text())
        self.assertNotIn('RB_NOSYNC',patch.read_text())


if __name__ == '__main__':
    unittest.main()
