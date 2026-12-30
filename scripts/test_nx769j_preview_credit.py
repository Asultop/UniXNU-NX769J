"""Compile the real preview producer with a simulated CPU1 mailbox."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest


USB = Path(__file__).resolve().parents[1] / 'package/usb'
CC = os.getenv('CC') or shutil.which('clang') or shutil.which('gcc')

HOST = r"""
#include <assert.h>
#include <string.h>
#include <stdint.h>
#include <stdio.h>
#define NX769J_OBSERVER_USB_STATUS 1
#define NX769J_RESIDENT_IO 1
#define NX769J_FAN_AUTO 1
#include "Nx769jEarlyConsole.h"
static struct nx_early_console nx769j_cdc_mailbox;
static unsigned early_writer;
static uint64_t clock_ticks=1000000;
static unsigned publishes;
static unsigned racing;
static unsigned append_fragment;
static int early_console(const char *src,unsigned size);
static inline uint64_t counter_ticks(void) { return clock_ticks; }
static void barrier(void *ctx) { (void)ctx; }
static void early_publish(const void *p) { (void)p; ++publishes; }
static void observer_invalidate(const void *p) {
    (void)p;
    if (racing) nx769j_cdc_mailbox.usb.sequence+=2;
    if (append_fragment && !--append_fragment) assert(early_console("!",1));
}
static int observer_active(void) { return nx769j_cdc_mailbox.owner==NX_EARLY_OWNER; }
int nx769j_cdc_observer_probe(void) {
    return observer_active() && nx769j_cdc_mailbox.magic==NX_EARLY_MAGIC &&
           nx_observer_usb_requested(nx769j_cdc_mailbox.pad);
}
"""
CASES = r"""
static struct nx_early_console *m=&nx769j_cdc_mailbox;
static struct nx_observer_usb_status s;
static char row[4560];
static int preview(unsigned n) {
    if (n && n<=sizeof(row)) {
        memset(row,'a',n);
        row[0]=row[n-1]='\n';
    }
    return nx769j_cdc_preview_row(row,n);
}
static void snapshot(void) {
    clock_ticks+=50000;
    s.sample_ticks=clock_ticks;
    assert(nx_observer_usb_publish(&m->usb,&s,barrier));
}
static void denied(unsigned n) {
    unsigned before=m->head, flushes=publishes;
    assert(!preview(n));
    assert(before==m->head && flushes==publishes);
}
static void split_log(const char *line,unsigned bytes) {
    unsigned start=m->head;
    // XNU forwards the timestamped copy one character at a time.
    for (unsigned i=0;line[i];++i) {
        assert(early_console(line+i,1));
        if (line[i]!='\n') denied(bytes);
    }
    assert(preview(bytes));
    assert(m->head==start+(uint32_t)strlen(line)+bytes);
    for (unsigned i=0;line[i];++i)
        assert(m->text[(start+i)%NX_EARLY_BYTES]==(uint8_t)line[i]);
    for (unsigned i=0;i<bytes;++i)
        assert(m->text[(start+strlen(line)+i)%NX_EARLY_BYTES]==(uint8_t)row[i]);
}
int main(void) {
    m->owner=NX_EARLY_OWNER; m->magic=NX_EARLY_MAGIC;
    uint32_t request=NX_OBSERVER_USB_REQUEST;
    memcpy(m->pad,&request,4);
    s.magic=NX_OBSERVER_USB_MAGIC; s.rx_generation=3;
    s.state=NX_OBSERVER_USB_LIVE|NX_OBSERVER_USB_DTR|NX_OBSERVER_USB_CONFIGURED|
            NX_OBSERVER_USB_XNU_WD|NX_OBSERVER_USB_EDL;
    denied(32);
    snapshot(); denied(32); denied(32);
    snapshot();
    assert(preview(32));
    assert(m->head==32 && !memcmp(m->text,row,32));
    // No observer progress. Refuse a whole row before it consumes log credit.
    for(unsigned i=0;i<7;i++) assert(preview(sizeof(row)));
    denied(sizeof(row));
    unsigned n=32768-m->head;
    assert(n && preview(n) && m->head==32768);
    denied(3);
    assert(early_console("panic\n",6) && !memcmp(m->text+32768,"panic\n",6));
    denied(3);
    s.console_tail=m->head; snapshot();
    early_writer=1; denied(256); assert(early_writer==1); early_writer=0;
    assert(preview(256));
    denied(0); denied(32769);
    // Wrap the counter and the ring together.
    m->head=UINT32_MAX-2; s.console_tail=m->head-100; snapshot();
    m->text[65532]='\n';
    assert(preview(5) && m->head==2);
    assert(!memcmp(m->text+65533,row,3) && !memcmp(m->text,row+3,2));
    s.console_tail=m->head+1; snapshot(); denied(32);
    s.console_tail=m->head; snapshot();
    clock_ticks+=100001; denied(32);
    snapshot(); denied(32); snapshot(); assert(preview(32));
    s.rx_generation++; snapshot(); denied(32); snapshot(); assert(preview(32));
    s.state&=~NX_OBSERVER_USB_DTR; snapshot(); denied(32);
    s.state|=NX_OBSERVER_USB_DTR; snapshot(); denied(32); snapshot(); assert(preview(32));
    racing=1; denied(32); racing=0;
    s.error=-1; snapshot(); denied(32);
    s.error=0; s.state|=NX_OBSERVER_USB_FAILED; snapshot(); denied(32);
    s.state&=~NX_OBSERVER_USB_FAILED; snapshot(); denied(32);
    snapshot(); assert(preview(32));
    // Head zero also occurs in the middle of a message at counter wrap.
    m->head=UINT32_MAX-12; s.console_tail=m->head; snapshot();
    split_log("NX769J SCAN seq=5 slot=1 latched=1 hash=abcd equal=1\n",618);
    split_log("NX769J COST seq=200 us=12 q=3 cold=0 compile=1 lock=0 timeout=0\n",3181);
    split_log("NX769J COST seq=232 us=34 q=4 cold=0 compile=2 lock=0 timeout=0\n",622);
    split_log("NX769J COST seq=1190 us=56 q=5 cold=0 compile=3 lock=0 timeout=0\n",624);
    // A CR is not the end of a CRLF pair. A newline earlier in a chunk
    // cannot terminate its trailing fragment.
    assert(early_console("x\ny\r",4)); denied(623);
    assert(early_console("\n",1)); assert(preview(623));
    // A missing LF must not starve previews. Require a stable, drained
    // cursor across two fresh publications from the same session.
    assert(early_console("partial",7)); denied(623);
    snapshot(); denied(623); snapshot(); denied(623);
    s.console_tail=m->head; snapshot(); denied(623); denied(623);
    ++s.rx_generation; snapshot(); denied(623); denied(623);
    snapshot(); assert(preview(623));
    assert(early_console("fragment",8)); s.console_tail=m->head; snapshot(); denied(623);
    clock_ticks-=1; snapshot(); denied(623);
    assert(early_console("!",1)); snapshot(); denied(623);
    s.console_tail=m->head; snapshot(); denied(623);
    snapshot(); assert(preview(623));
    // A writer can begin after the observer supplied an idle cursor.
    // Recheck the ring while holding its writer, never during sampling.
    s.console_tail=m->head; snapshot(); early_writer=1; denied(623); early_writer=0;
    snapshot(); append_fragment=2;
    assert(!preview(623) && !append_fragment && m->head==s.console_tail+1);
    // A cursor change without a fresh publication cannot certify idle.
    ++m->usb.console_tail; denied(623);
    assert(early_console("\n",1));
    s.console_tail=m->head; snapshot(); assert(preview(623));
    assert(!nx769j_cdc_preview_row("xx\n",3));
    assert(!nx769j_cdc_preview_row("\nxx",3));
    assert(!nx769j_cdc_preview_row(NULL,1));
    // Simulate an attached host that stops draining for 2 s. Keep
    // console bytes even with an attempt every 2 ms and 20 Hz status.
    s.console_tail=m->head;
    snapshot();
    unsigned accepted=0, refused=0;
    for (unsigned i=0;i<1000;i++) {
        if (i && !(i%25)) {
            clock_ticks-=50000;
            snapshot();
        }
        if (preview(623)) ++accepted;
        else ++refused;
        assert(early_console("ok\n",3));
        assert((uint32_t)(m->head-s.console_tail)<=32768+3000);
        clock_ticks+=2000;
    }
    assert(accepted && refused && (uint32_t)(m->head-s.console_tail)==accepted*623+3000);
    s.console_tail=m->head; snapshot();
    assert(preview(623));
    clock_ticks+=300000;
    snapshot(); denied(32);
    snapshot(); assert(preview(32));
    ++m->usb.sample_ticks; denied(32);
    snapshot(); denied(32);
    snapshot(); assert(preview(32));
    m->usb.sequence=2;
    ++m->usb.sample_ticks; ++clock_ticks;
    denied(32);
    snapshot(); assert(preview(32));
    m->usb.sequence=UINT32_MAX-1;
    snapshot(); assert(m->usb.sequence==2);
    struct nx_observer_usb_status last={0};
    assert(nx769j_cdc_fan_sample(&last)==NX_USB_CURRENT);
    uint64_t stamp=last.sample_ticks;
    racing=1;
    assert(nx769j_cdc_fan_sample(&last)==NX_USB_PUBLISHING);
    assert(!nx769j_cdc_observer_status(&last));
    racing=0;
    clock_ticks+=1000001;
    assert(nx769j_cdc_fan_sample(&last)==NX_USB_INVALID && last.sample_ticks==stamp);
    snapshot();
    assert(nx769j_cdc_fan_sample(&last)==NX_USB_CURRENT && last.sample_ticks>stamp);
    m->owner=0; denied(32);
    assert(nx769j_cdc_fan_sample(&last)==NX_USB_INVALID);
    assert(!early_writer);
    puts("PASS line boundaries, idle recovery, observer pressure, retained log credit, wrap and restart");
}
"""


@unittest.skipUnless(CC, 'requires C compiler')
class PreviewCredit(unittest.TestCase):
    def test_mailbox(self):
        src = (USB/'Nx769jCdc.c').read_text(encoding='utf-8')
        status = '#ifdef NX769J_OBSERVER_USB_STATUS\n' + src[
            src.index('static enum nx_usb_snapshot observer_snapshot('):src.index('/* Before thread_bootstrap')]
        writer = src[src.index('/* The observer reads uncached.'):src.index('#ifdef NX769J_OBSERVER_USB_STATUS\n#include "Nx769jObserverClient.inc"')]
        # Drop the enclosing NX769J_CDC_EARLY terminator only.
        writer = writer[:writer.rindex('#endif')].rstrip()
        code = (status + writer).replace('__asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));', 'hz=1000000;')
        with tempfile.TemporaryDirectory() as work:
            exe = Path(work)/'credit.exe'
            subprocess.run([CC, '-std=c11', '-Wall', '-Wextra', '-Werror', '-O2',
                            '-I', USB, *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG',
                            '-x', 'c', '-', '-o', exe], cwd=work, input=HOST + code + '\n' + CASES,
                           text=True, check=True)
            subprocess.run([exe], cwd=work, timeout=10, check=True)


if __name__ == '__main__':
    unittest.main()
