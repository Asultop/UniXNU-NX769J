"""Exercise the real Resident preview writer across orderly stop transitions."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


USB = Path(__file__).resolve().parents[1] / 'package/usb'
CC = os.environ.get('CC') or shutil.which('clang') or shutil.which('gcc')

HOST = r'''
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include <setjmp.h>
#define NX769J_OBSERVER_USB_STATUS 1
#define NX769J_RESIDENT_IO 1
#define NX769J_ORDERLY_EDL 1
#include "Nx769jEarlyConsole.h"
typedef int thread_t;
typedef int wait_result_t;
#define THREAD_NULL 0
#define KERN_SUCCESS 0
static struct nx_early_console nx769j_cdc_mailbox;
static struct nx_early_console *m = &nx769j_cdc_mailbox;
static unsigned early_writer, early_busy, cdc_heartbeat_running = 1;
static unsigned state, snapshots, racing, interrupted, refused, calls;
static uint64_t now = 1000000;
static void (*worker)(void *, wait_result_t);
static jmp_buf finished;
static int current_thread(void) { return 17; }
static void thread_deallocate(thread_t t) { assert(t == 17); }
static void thread_terminate(thread_t t) { assert(t == 17); }
static int kernel_thread_start(void (*f)(void *, wait_result_t), void *arg, thread_t *t) {
    assert(!arg);
    if (refused) return 1;
    worker = f; *t = 17; return 0;
}
static uint64_t counter_ticks(void) { return now; }
static void early_publish(const void *p) { (void)p; }
static void barrier(void *p) { (void)p; }
static int observer_active(void) { return m->owner == NX_EARLY_OWNER; }
int nx769j_cdc_observer_probe(void) { return observer_active(); }
static void observer_invalidate(const void *line);
uint32_t nx769j_ufs_shutdown_state(void) { return state; }
int nx769j_driver_parked(void) { return 1; }
'''

CASES = r'''
static void observer_invalidate(const void *line) {
    if (line == &m->usb) {
        ++snapshots;
        if (racing) {
            racing = 0;
            // The worker becomes the reboot owner while credit is sampled.
            __atomic_store_n(&nx_stop_thread, current_thread(), __ATOMIC_RELEASE);
        }
    }
}
static void publish(void) {
    struct nx_observer_usb_status s = {0};
    s.magic = NX_OBSERVER_USB_MAGIC;
    s.rx_generation = 1;
    s.state = NX_OBSERVER_USB_LIVE | NX_OBSERVER_USB_DTR | NX_OBSERVER_USB_CONFIGURED |
              NX_OBSERVER_USB_XNU_WD | NX_OBSERVER_USB_EDL;
    s.sample_ticks = (now += 50000);
    s.console_tail = m->head;
    assert(nx_observer_usb_publish(&m->usb, &s, barrier));
}
#define TRY(s) nx769j_cdc_preview_row(s, sizeof(s)-1)
#define V3 "\nNX769J FB V3 7 1432 189926947 1014 1 crc pixels\n"
#define MINI "\nNX769J MINI V1 36 1699 216626809 185 crc pixels\n"
static void no_preview(void) {
    unsigned head = m->head, count = snapshots;
    for (unsigned i = 0; i < 1040; ++i) {
        assert(!TRY(V3) && !TRY(MINI));
    }
    assert(m->head == head && count == snapshots && !early_writer && !early_busy);
}
int reboot_kernel(int how, char *message) {
    assert(!how && !message && nx_stop_thread == current_thread());
    ++calls;
    no_preview();
    const char debug[] = "GPU drain\nUFS STOP\n";
    unsigned head = m->head;
    nx769j_cdc_console(debug, sizeof(debug)-1);
    assert(m->head == head + sizeof(debug)-1 && !memcmp(m->text+head, debug, sizeof(debug)-1));
    if (interrupted) return 1;
    state = 0x1e5b;
    nx769j_cdc_orderly_finish(0);
    assert(0);
    return 0;
}
static void request(void) {
    m->stop_command = 0; m->stop_ack = 0; m->stop_status = 0;
    nx_stop_token = 0; worker = NULL;
    state = NX_UFS_ADMITTED | NX_UFS_HFSX | NX_UFS_PHYSICAL;
    nx_stop_poll();
    assert(m->stop_ready == NX_STOP_MAGIC && TRY(V3));
    m->stop_command = (now & ~1ull) | 1;
    nx_stop_poll();
    assert(!m->stop_ready && TRY(MINI)); // queued or refused, no worker ownership yet
}
int main(void) {
    m->owner = NX_EARLY_OWNER; m->swipe_ready = NX_SWIPE_MAGIC;
    nx769j_cdc_console("boot\n", 5);
    publish(); assert(!TRY(V3)); publish(); assert(TRY(V3) && TRY(MINI));
    refused = 1; request();
    assert(!worker && m->stop_status == NX_STOP_FAILED && TRY(V3));
    refused = 0; request();
    state |= NX_UFS_HW_ERROR; worker(NULL, 0);
    assert(!calls && m->stop_status == NX_STOP_FAILED && TRY(V3));
    request(); cdc_heartbeat_running = 0; worker(NULL, 0); cdc_heartbeat_running = 1;
    assert(!calls && m->stop_status == NX_STOP_FAILED && TRY(V3));
    request(); interrupted = 1; worker(NULL, 0);
    assert(calls == 1 && m->stop_status == NX_STOP_FAILED && TRY(MINI));
    request(); interrupted = 0;
    unsigned head = m->head;
    racing = 1;
    assert(!TRY(V3) && !racing && !early_writer && m->head == head);
    __atomic_store_n(&nx_stop_thread, THREAD_NULL, __ATOMIC_RELEASE);
    assert(TRY(V3));
    if (!setjmp(finished)) { worker(NULL, 0); assert(0); }
    assert(calls == 2 && m->stop_status == 0x91e5b && m->stop_ack == m->stop_command);
    no_preview();
    assert(!memcmp(m->text, "boot\n" V3 MINI, sizeof("boot\n" V3 MINI)-1));
}
'''


@unittest.skipUnless(CC, 'requires a C compiler')
class PreviewStop(unittest.TestCase):
    def test_stop_window(self):
        cdc = (USB / 'Nx769jCdc.c').read_text()
        observer = (USB / 'Nx769jObserverClient.inc').read_text()
        status = '#ifdef NX769J_OBSERVER_USB_STATUS\n' + cdc[
            cdc.index('static enum nx_usb_snapshot observer_snapshot('):cdc.index('/* Before thread_bootstrap')]
        writer = cdc[cdc.index('/* The observer reads uncached.'):cdc.index('#ifdef NX769J_OBSERVER_USB_STATUS\n'
                                                                          '#include "Nx769jObserverClient.inc"')]
        console = observer[observer.index('void nx769j_cdc_console('):observer.index('void nx769j_cdc_start(')]
        stop = (USB / 'Nx769jOrderlyEdl.inc').read_text()
        code = HOST + status + writer[:writer.rindex('#endif')] + stop + console + CASES
        code = code.replace('for (;;) __asm__ volatile("wfe");', 'longjmp(finished, 1);')
        code = code.replace('__asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));', 'hz = 1000000;')
        with TemporaryDirectory() as work:
            exe = Path(work) / 'preview-stop.exe'
            subprocess.run([CC, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-I', USB,
                            *shlex.split(os.getenv('CFLAGS', '')), '-UNDEBUG', '-x', 'c', '-', '-o', exe],
                           cwd=work, input=code, text=True, check=True)
            subprocess.run([exe], cwd=work, timeout=5, check=True)


if __name__ == '__main__':
    unittest.main()
