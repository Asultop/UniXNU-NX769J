/* SPDX-License-Identifier: MIT */
/* Source-linked CDC bridge. No controller, DMA, display or battery startup. */
#ifdef NX769J_FAN_AUTO
#include "Nx769jFanCutoff.h"
extern void nx769j_fan_cutoff(void);
void nx769j_fan_arm_observer(unsigned on);
void nx769j_fan_arm_observer(unsigned on)
{
    uint32_t tag = on ? NX_FAN_ARMED : 0;
    for (unsigned i = 0; i < 4; ++i) nx769j_cdc_mailbox.pad[4+i]=(uint8_t)(tag>>(8*i));
    early_publish(nx769j_cdc_mailbox.pad);
    barrier(NULL);
}
#endif
static unsigned cdc_heartbeat_running;
static thread_t cdc_heartbeat_thread;
#if defined(NX769J_ORDERLY_EDL) && NX769J_ORDERLY_EDL
#include "Nx769jOrderlyEdl.inc"
#endif

void nx769j_cdc_kernel_heartbeat(unsigned trip)
{
#ifdef NX769J_FAN_AUTO
    if (trip) nx769j_fan_cutoff();
#endif
    if (!observer_active()) return;
    uint32_t *beat=&nx769j_cdc_mailbox.heartbeat;
    uint32_t next=__atomic_load_n(beat,__ATOMIC_RELAXED);
    if (next==NX_WD_TRIP) return;
    next++;
    if (next==NX_WD_TRIP) next=1;
    __atomic_store_n(beat,trip ? NX_WD_TRIP : next,__ATOMIC_RELEASE);
    early_publish(beat);
    // CPU1 is an uncached reader. Complete this CPU's clean before return.
    barrier(NULL);
}

void nx769j_cdc_thermal_sample(int peak,unsigned flags)
{
    if (!observer_active()) return;
    nx769j_cdc_mailbox.peak_dC=peak;
    nx769j_cdc_mailbox.thermal_flags=flags;
    early_publish(&nx769j_cdc_mailbox.peak_dC);
    barrier(NULL);
}

static void cdc_heartbeat_worker(void *unused,wait_result_t result)
{
    (void)unused;(void)result;
    while (__atomic_load_n(&cdc_heartbeat_running,__ATOMIC_ACQUIRE)) {
#ifdef NX769J_RESIDENT_IO
        extern int nx769j_resident_sample(void);
        int sample=nx769j_resident_sample();
        if (sample) nx769j_cdc_kernel_heartbeat(sample<0);
#if defined(NX769J_ORDERLY_EDL) && NX769J_ORDERLY_EDL
        if (sample>0) nx_stop_poll();
#endif
#else
        nx769j_cdc_kernel_heartbeat(0);
#endif
        IOSleep(100);
    }
    thread_terminate(current_thread());
}

int nx769j_cdc_heartbeat_start(void)
{
    thread_t thread=THREAD_NULL;
    if (__atomic_exchange_n(&cdc_heartbeat_running,1,__ATOMIC_ACQ_REL)) return 1;
    if (kernel_thread_start(cdc_heartbeat_worker,NULL,&thread)!=KERN_SUCCESS) {
        __atomic_store_n(&cdc_heartbeat_running,0,__ATOMIC_RELEASE);
        return 0;
    }
    cdc_heartbeat_thread=thread;
    thread_deallocate(thread);
    return 1;
}

void nx769j_cdc_heartbeat_stop(void)
{
#ifdef NX769J_FAN_AUTO
    nx769j_fan_cutoff();
#endif
    __atomic_store_n(&cdc_heartbeat_running,0,__ATOMIC_RELEASE);
    cdc_heartbeat_thread=THREAD_NULL;
}

int nx769j_cdc_observer_wait(struct nx_observer_usb_status *out,uint64_t deadline_ms)
{
    uint64_t ns=0,begin,now;
    if (!out) return 0;
    absolutetime_to_nanoseconds(mach_absolute_time(),&ns);begin=ns/1000000;
    do {
        absolutetime_to_nanoseconds(mach_absolute_time(),&ns);now=ns/1000000;
        if (now>=deadline_ms || now<begin || now-begin>=100) return 0;
        if (nx769j_cdc_observer_status(out)) return 1;
        IOSleep(1);
    } while (1);
}
void nx769j_cdc_console(const char *src,unsigned size)
{
    if (!src || !size || !observer_active()) return;
    if (!early_console(src,size)) __atomic_add_fetch(&early_busy,1u,__ATOMIC_RELAXED);
}
void nx769j_cdc_start(void)
{
    if (!observer_active()) { nx769j_cdc_stage=0xe03;return; }
    for (unsigned i=0;i<4;++i) nx769j_cdc_mailbox.pad[i]=(uint8_t)(NX_OBSERVER_USB_REQUEST>>(i*8));
    early_publish(nx769j_cdc_mailbox.pad);barrier(NULL);
    nx769j_early_stage(18);
    static const char marker[]="NX769J XNU " NX769J_CDC_BUILD " kernel_bootstrap_thread irqs on\r\n";
    nx769j_cdc_console(marker,sizeof(marker)-1);
}
void nx769j_cdc_panic_wait(void)
{
#ifdef NX769J_FAN_AUTO
    nx769j_fan_cutoff();
#endif
    if (!observer_active()) return;
    nx769j_early_stage(30);
    for (;;) __asm__ volatile("wfe"); // The observer retains watchdog/EDL ownership.
}
void nx769j_cdc_panic(const char *message,unsigned length)
{
    if (message!=nx769j_cdc_panic_text || !length || length>sizeof(nx769j_cdc_panic_text)) return;
    nx769j_cdc_console(message,length);nx769j_cdc_panic_wait();
}
