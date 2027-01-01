/* SPDX-License-Identifier: MIT */
/* 24A446 supervised RAM boot only. CPU1 never waits for
 * or draws console text. No new framebuffer mappings or USB readers. */
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <console/video_console.h>
#include <kern/thread.h>
#include <kern/sched_prim.h>
#include <machine/machine_routines.h>
#include <pexpert/pexpert.h>
#include "Nx769jEarlyConsole.h"
#include "Nx769jCdcWatchdog.h"
#define NX_FILESET_FULLSCREEN 1
#include "Nx769jBootLog.h"
#include "../cpu/ObserverSmp.h"

extern unsigned nx769j_cdc_busy_count(void);

extern struct vc_info vinfo;
extern unsigned char iso_font[256 * 16];
extern struct nx_early_console nx769j_cdc_mailbox;

#define NX_PANEL_PA 0xe3940000ULL
#define NX_PANEL_W 1116u
#define NX_PANEL_H 2480u
#define NX_LOGO_ROWS 10u
_Static_assert(NX_LOG_X + NX_LOG_WIDTH <= NX_PANEL_W && NX_LOG_Y + (NX_LOGO_ROWS + 1u) * 32u < NX_PANEL_H / 3,
    "Keep the overlay clear of the verified logo");
_Static_assert(NX_BOOT_WIDTH == NX_PANEL_W && NX_BOOT_HEIGHT == NX_PANEL_H,
    "Full-screen file set log needs the measured portrait GOP");

/* The scanout producer increments the generation BEFORE overwriting a
 * frame. Odd tickets block rendering. Only a verified logo reopens it. */
static unsigned generation;
extern unsigned nx769j_console_cdc_only;

static int handed_off(void)
{
    return __atomic_load_n(&nx769j_console_cdc_only, __ATOMIC_ACQUIRE) != 0;
}
static IOSimpleLock *row_lock;
static struct nx_boot_log logbook;
static unsigned cursor;

void nx769j_panel_prepare(void)
{
    if (handed_off()) return;
    __atomic_fetch_or(&generation, 1u, __ATOMIC_ACQ_REL);
    // Drain a scanline begun on another XNU core. The odd ticket prevents
    // new writers until the entire frame has been copied and classified.
    if (row_lock && !handed_off()) {
        IOSimpleLockLock(row_lock);
        IOSimpleLockUnlock(row_lock);
    }
}

static int release_panel(void)
{
    if (handed_off()) return 0;
    nx769j_panel_prepare();
    return !__atomic_exchange_n(&nx769j_console_cdc_only, 1u, __ATOMIC_ACQ_REL);
}

/* A confirmed scanout owns a different surface. No CPU copy number or
 * readable GOP view exists for that page. Never invoke this at submission. */
void nx769j_direct_content_latched(void)
{
    if (release_panel())
        printf("NX769J panel handoff direct=latched console=cdc-only\n");
}

void nx769j_panel_complete(int logo, unsigned copy)
{
    if (handed_off()) return;
    if (!logo) {
        if (release_panel())
            printf("NX769J panel handoff copy=%u console=cdc-only\n", copy);
        return;
    }
    __atomic_add_fetch(&generation, 1u, __ATOMIC_RELEASE);
    if (copy <= 3) printf("NX769J panel logo copy=%u\n", copy);
}

static int mapping_valid(void)
{
    return vinfo.v_physaddr == NX_PANEL_PA && vinfo.v_baseaddr && !(vinfo.v_baseaddr & 3) &&
        vinfo.v_depth == 32 && !vinfo.v_rotate && vinfo.v_width == NX_PANEL_W &&
        vinfo.v_height == NX_PANEL_H && vinfo.v_rowbytes == NX_PANEL_W * 4;
}

/* The published head bounds a best-effort, read-only tail. The producer
 * never acquires a display lock. Skip old traffic after a scheduling gap. */
static void consume(struct nx_boot_log *log, unsigned *position)
{
    struct nx_early_console *m = &nx769j_cdc_mailbox;
    unsigned end = __atomic_load_n(&m->head, __ATOMIC_ACQUIRE);
    // A V2 preview can publish about 20 KiB between panel refreshes.
    // Leave half the ring to live writers and filter USB rows in nx_log_byte.
    if (end - *position > NX_EARLY_BYTES / 2) {
        *position = end - NX_EARLY_BYTES / 2;
        log->skip = 1;
        log->length = 0;
    }
    while (*position != end) {
        uint8_t c = __atomic_load_n(&m->text[*position & (NX_EARLY_BYTES - 1)], __ATOMIC_RELAXED);
        nx_log_byte(log, c);
        (*position)++;
    }
}

static int paint(const struct nx_boot_log *log, unsigned ticket, int fault)
{
    const char *title = fault ? "NX769J   XNU PANIC   |   USB CDC" :
        (ticket ? "NX769J   iOS 27   |   XNU + GOP   |   USB CDC" : "NX769J   iOS 27   |   XNU   |   USB CDC");
    // Before the first producer the whole GOP belongs to the boot log.
    // A verified logo grants only the original strip at the top. A real
    // content frame closes all rendering, including the panic path.
    const unsigned visible = log->serial < NX_LOG_ROWS ? log->serial : NX_LOG_ROWS;
    const unsigned height = ticket ? (NX_LOGO_ROWS + 1u) * 32u : NX_PANEL_H;
    unsigned checked = 0, body = 0;
    for (unsigned y = 0; y < height; y++) {
        const unsigned row = y / 32;
        const unsigned last = (log->next + NX_LOG_ROWS - 1) % NX_LOG_ROWS;
        const char *text = row ? log->lines[(log->next + NX_LOG_ROWS - NX_LOGO_ROWS + row - 1) % NX_LOG_ROWS] : title;
        const unsigned ink = !row ? (fault ? 0xffff7050u : 0xff53e0f0u) :
            (row == NX_LOGO_ROWS ? 0xffffffffu : 0xffc5d4e0u);
        if (!IOSimpleLockTryLock(row_lock)) return 0;
        int ok = !handed_off() && __atomic_load_n(&generation, __ATOMIC_ACQUIRE) == ticket && mapping_valid();
        if (ok) {
            volatile uint32_t *line = (volatile uint32_t *)vinfo.v_baseaddr +
                (ticket ? NX_LOG_Y + y : y) * NX_PANEL_W;
            if (ticket) nx_log_scanline(line + NX_LOG_X, iso_font, text, y % 32, ink);
            else nx_boot_row(line, iso_font, log, y, title, 20, fault);
            line += NX_LOG_X;
            if (y / 32 == (ticket ? 0u : 1u) && !(y & 1)) {
                unsigned bits = iso_font['N' * 16 + y % 32 / 2];
                for (unsigned bit = 0; bit < 8; bit++)
                    if ((bits & (1u << bit)) && line[2 * bit] == (ticket ? ink : 0xff69d9f5u)) checked++;
            } else if (visible && row == (ticket ? NX_LOGO_ROWS : NX_LOG_Y / 32 + visible - 1) && !(y & 1)) {
                const char *newest = log->lines[last];
                for (unsigned x = 0; x < NX_LOG_COLUMNS && newest[x]; x++) {
                    unsigned bits = iso_font[(unsigned char)newest[x] * 16 + (y % 32) / 2];
                    if (bits && line[x * 16 + 2 * __builtin_ctz(bits)] ==
                        (ticket ? ink : 0xffffffffu)) body++;
                }
            }
        }
        IOSimpleLockUnlock(row_lock);
        if (!ok) return 0;
    }
    __asm__ volatile("dsb sy" ::: "memory");
    return checked ? (int)body + 1 : 0;
}

static void panel_worker(void *unused, wait_result_t result)
{
    unsigned last_ticket = ~0u, last_serial = 0;
    while (!handed_off()) {
        unsigned ticket = __atomic_load_n(&generation, __ATOMIC_ACQUIRE);
        if (!(ticket & 1)) {
            consume(&logbook, &cursor);
            int check = (ticket != last_ticket || last_serial != logbook.serial) ? paint(&logbook, ticket, 0) : 0;
            if (check && __atomic_load_n(&generation, __ATOMIC_ACQUIRE) == ticket) {
                if (ticket != last_ticket) printf("NX769J panel readback=%u lines=%u body=%u\n",
                    ticket / 2, logbook.serial, (unsigned)(check - 1));
                last_ticket = ticket;
                last_serial = logbook.serial;
            }
        }
        IOSleep(250);
    }
    thread_terminate(current_thread());
}

static int flag(const char *arg)
{
    unsigned value = 0;
    return PE_parse_boot_argn(arg, &value, sizeof(value)) && value == 1;
}

/* The SMP sampler is the sole writer. CPU1 reads this cache line with the
 * MMU off, even when DWC3 has no host. A thermal trip stays latched. */
static unsigned kernel_watchdog;
static volatile uint32_t smp_wake_pending;
static uintptr_t smp_wake_event;

void nx769j_smp_wake(void)
{
    if (!__atomic_exchange_n(&smp_wake_pending, 1u, __ATOMIC_ACQ_REL))
        thread_wakeup((event_t)&smp_wake_event);
}

static void smp_wait(unsigned ms)
{
    for (;;) {
        if (__atomic_exchange_n(&smp_wake_pending, 0u, __ATOMIC_ACQ_REL)) return;
        wait_result_t result = assert_wait_timeout((event_t)&smp_wake_event, THREAD_UNINT,
                                                   ms, NSEC_PER_MSEC);
        if (result != THREAD_WAITING) continue;
        if (__atomic_exchange_n(&smp_wake_pending, 0u, __ATOMIC_ACQ_REL))
            clear_wait(current_thread(), THREAD_AWAKENED);
        else
            thread_block(THREAD_CONTINUE_NULL);
        return;
    }
}

void nx769j_thermal_sample(int peak, unsigned flags);
void nx769j_thermal_sample(int peak, unsigned flags)
{
    if (!kernel_watchdog || nx769j_cdc_mailbox.heartbeat == NX_WD_TRIP) return;
    nx769j_cdc_mailbox.peak_dC = peak;
    nx769j_cdc_mailbox.thermal_flags = flags;
    __asm__ volatile("dc cvac, %0\n\tdsb sy" :: "r"(&nx769j_cdc_mailbox.heartbeat) : "memory");
}

void nx769j_kernel_heartbeat(unsigned trip);
void nx769j_kernel_heartbeat(unsigned trip)
{
    if (!kernel_watchdog) return;
    uint32_t *beat = &nx769j_cdc_mailbox.heartbeat;
    if (*beat == NX_WD_TRIP) return;
    uint32_t next = *beat + 1;
    if (next == NX_WD_TRIP) next = 1;
    *beat = trip ? NX_WD_TRIP : next;
    __asm__ volatile("dc cvac, %0\n\tdsb sy" :: "r"(beat) : "memory");
    if (trip || next == 1 || next % 100 == 0)
        printf("NX769J WD kernel beat=%u trip=%u limit_dC=900 warn_dC=850\n", *beat, trip);
}

// Keep policy sampling independent of boot text painting and GOP ownership.
static void smp_worker(void *unused, wait_result_t result)
{
    unsigned control = flag("nx769j-epss") && !flag("nx769j-opp-ro");
    kernel_watchdog = control && flag("nx769j-kick");
    const unsigned interval = control ? 50 : 250;
    unsigned next = 1000;
    uint64_t elapsedNs = 0;
    uint64_t cycle = mach_absolute_time();
    for (;;) {
        smp_wait(interval);
        const uint64_t now = mach_absolute_time();
        uint64_t deltaNs = 0;
        absolutetime_to_nanoseconds(now - cycle, &deltaNs);
        cycle = now;
        elapsedNs += deltaNs;
        const uint64_t target = (uint64_t)next * NSEC_PER_MSEC;
        const unsigned report = elapsedNs >= target;
        if (report) {
            elapsedNs -= target;
            next = next == 1000 ? 3000 : 5000;
        }
        nx_observer_smp_sample(report ? nx769j_cdc_busy_count() : 0, report, control);
    }
}

static unsigned enabled;
void nx769j_panel_start(void)
{
    static unsigned started;
    if (!flag("nx769j-cdc-wd") || !flag("nx769j-cdc-early") ||
        __atomic_exchange_n(&started, 1, __ATOMIC_ACQ_REL)) return;

    // EPSS, TSENS and the board surveys do not depend on a usable console.
    // Keep a single sampler even when the display path is retried.
    uint64_t mask = 0;
    const int report_smp = PE_parse_boot_argn("cpumask", &mask, sizeof(mask)) && mask == 0xfd && flag("smp") &&
        flag("armcpu-spi-ipi") && flag("armcpu-self-ipi") && flag("armcpu-diagnostics");
    if (report_smp) {
        thread_t sampler = THREAD_NULL;
        int status = kernel_thread_start(smp_worker, NULL, &sampler);
        if (status == KERN_SUCCESS) thread_deallocate(sampler);
        else printf("NX769J SMP worker failed=%d\n", status);
    }

    PE_Video v = {0};
    if (!flag("nx769j-fb") || (!report_smp && !flag("cpus")) || !flag("offline-legacy-cpu-present") ||
        PE_current_console(&v) || v.v_display != 1 || v.v_baseAddr != NX_PANEL_PA ||
        v.v_width != NX_PANEL_W || v.v_height != NX_PANEL_H || v.v_depth != 32 ||
        v.v_rotate || v.v_offset || v.v_rowBytes != NX_PANEL_W * 4) return;
    row_lock = IOSimpleLockAlloc();
    if (!row_lock) return;
    thread_t thread = THREAD_NULL;
    int rc = kernel_thread_start(panel_worker, NULL, &thread);
    if (rc == KERN_SUCCESS) {
        __atomic_store_n(&enabled, 1, __ATOMIC_RELEASE);
        thread_deallocate(thread);
    }
    printf("NX769J panel start=%d mapped=%d\n", rc, mapping_valid());
}

/* The panic CPU is about to park. Avoid the scheduler, allocation, recursive
 * printing and the potentially interrupted worker's scratch buffer. */
void nx769j_panel_panic(void)
{
    static struct nx_boot_log fault;
    unsigned ticket = __atomic_load_n(&generation, __ATOMIC_ACQUIRE);
    if (!__atomic_load_n(&enabled, __ATOMIC_ACQUIRE) || (ticket & 1) ||
        handed_off() || !mapping_valid()) return;
    unsigned pos = 0;
    consume(&fault, &pos);
    if (fault.length) nx_log_byte(&fault, '\n');
    paint(&fault, ticket, 1);
}
