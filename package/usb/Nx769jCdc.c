/* SPDX-License-Identifier: MIT */
#include <IOKit/IOLib.h>
#include <kern/thread.h>
#include <mach/mach_time.h>
#include <machine/machine_routines.h>
#include <pexpert/pexpert.h>
#include "Dwc3.h"
#include "Nx769jEdl.h"
#include "Nx769jScreenshot.h"
#include "Nx769jEdlRequest.h"
#include "Nx769jCdcWatchdog.h"
#include "Dwc3Regs.h"
#include "QcomUsbDmaDomain.h"

/* Set once by the boot panel after the first non-logo surface copy.
 * Profiles without that producer leave the normal console enabled. */
unsigned nx769j_console_cdc_only;

#ifndef NX769J_CDC_BUILD
#define NX769J_CDC_BUILD "20F66"
#endif
/* The XNU archive keeps late console services while the observer still owns
 * the early handoff. The normal controller path initializes them after boot. */
#define nx_cdc_map ml_io_map
#define nx_cdc_pa ml_static_vtop
#define NX_USB_LOG printf
#ifdef NX769J_OBSERVER_USB_STATUS
#ifndef NX769J_CDC_EARLY
#error "Observer-backed native CDC requires the early mailbox ABI"
#endif
static void barrier(void *cookie) { (void)cookie;__asm__ volatile("dsb sy" ::: "memory"); }
static uint64_t counter_ticks(void) {
    uint64_t value;__asm__ volatile("isb\n\tmrs %0, cntvct_el0" : "=r"(value));return value;
}
volatile uint32_t nx769j_cdc_stage;
#else
#include "Nx769jCdcHardware.h"
#endif

#ifndef NX769J_OBSERVER_USB_STATUS
static unsigned active, busy, panic_edl, edl_request;
#if !defined(NX769J_CDC_EARLY) || defined(NX769J_CDC_LATE_FEATURES)
static unsigned shot_enabled;
#endif
static struct nx_edl_request_state edl_line;
static unsigned edl_wanted;
#ifndef NX769J_CDC_EARLY
/* Console-driven key injection, for telling a key that was never pressed from a
 * press that never reached SpringBoard. Gated by nx769j-keyinject. */
static unsigned keyinject, key_used, key_dropped;
static char key_line[64];
extern void nx769j_keys_inject(int key, int down);
extern void nx769j_spmi_command(const char *line);
/* The battery service owns its own console grammar; the weak reference keeps this
 * archive independent of whether it is linked. */
extern void Nx769jBatteryCommand(const char *line) __attribute__((weak));
#endif
extern void Nx769jBatteryBoot(void) __attribute__((weak));
static struct nx_wd watchdog;
static struct nx_wd_line feed_line;
static struct nx_tx_watch tx_watch;
#define GUARD_REARM_TRIES 8
#define GUARD_DROP_LOG_SECONDS 15
static uint32_t cdc_rx_bytes, cdc_stalls, cdc_rearms;
static uint64_t cdc_dropped, cdc_last_drop_log;
#endif
char nx769j_cdc_panic_text[2048];
uint32_t nx769j_cdc_fw;
/* Named executable storage for the optional out-of-tree panic screen.
 * The packer checks its extent and contents before filling it on a copy. */
__asm__(".pushsection __TEXT,__text,regular,pure_instructions\n"
        ".p2align 2\n.globl _nx769j_cdc_screen\n_nx769j_cdc_screen:\n.space 4096\n"
        ".globl _nx769j_cdc_screen_end\n_nx769j_cdc_screen_end:\n.long 0\n.popsection");


#ifdef NX769J_CDC_EARLY
#include "Nx769jEarlyConsole.h"
#ifdef NX769J_BOOT_PANEL
extern void nx769j_panel_start(void);
extern void nx769j_panel_panic(void);
#endif
/* DarwinBoot finds the unique aligned magic in writable kernel data. */
struct nx_early_console nx769j_cdc_mailbox __attribute__((aligned(64))) = { .magic = NX_EARLY_MAGIC };
static unsigned early_writer;
static unsigned early_busy;
#if defined(NX769J_BOOT_PANEL) || defined(NX769J_OBSERVER_USB_STATUS)
#include "Nx769jSwipe.h"
static unsigned hot_profile;
unsigned nx769j_hot_profile(void);
unsigned nx769j_hot_profile(void)
{
    return __atomic_load_n(&hot_profile, __ATOMIC_ACQUIRE);
}
uint64_t nx769j_swipe_poll(void);
uint64_t nx769j_swipe_poll(void)
{
    /* Called only by the Goodix worker after HID startup. The loader and
     * watchdog retain the original offsets. CPU1 never owns their lines. */
    static uint64_t last, hz;
    struct nx_early_console *m = &nx769j_cdc_mailbox;
    if (m->owner != NX_EARLY_OWNER) return 0;
    if (!m->swipe_ready) {
        __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));
        if (!hz || hz > UINT32_MAX) return 0;
        __asm__ volatile("dc civac, %0\n\tdsb sy" :: "r"(&m->swipe_command) : "memory");
        m->swipe_ready = NX_SWIPE_MAGIC;
        m->hot_version = NX_HOT_MAGIC;
        __asm__ volatile("dc cvac, %0\n\tdsb sy" :: "r"(&m->swipe_ready) : "memory");
    }
    __asm__ volatile("dc ivac, %0\n\tdsb sy" :: "r"(&m->swipe_command) : "memory");
    uint64_t hot = __atomic_load_n(&m->hot_command, __ATOMIC_ACQUIRE);
    if (hot != m->hot_ack && (hot >> 32) && (uint32_t)hot <= 4) {
        __atomic_store_n(&hot_profile, (unsigned)hot, __ATOMIC_RELEASE);
        __atomic_store_n(&m->hot_ack, hot, __ATOMIC_RELEASE);
        __asm__ volatile("dc cvac, %0\n\tdsb sy" :: "r"(&m->hot_ack) : "memory");
        printf("NX769J HOT seq=%u profile=%u\n", (unsigned)(hot >> 32), (unsigned)hot);
    }
    uint64_t word = __atomic_load_n(&m->swipe_command, __ATOMIC_ACQUIRE);
    if (word == last) return 0;
    last = word;
    return nx_swipe_fresh(word, counter_ticks(), hz) ? word : 0;
}

unsigned nx769j_cdc_busy_count(void);
unsigned nx769j_cdc_busy_count(void)
{
    return __atomic_load_n(&early_busy, __ATOMIC_RELAXED);
}
#endif

static inline int observer_active(void)
{
    return nx769j_cdc_mailbox.owner == NX_EARLY_OWNER;
}

static inline void early_publish(const void *ptr)
{
    __asm__ volatile("dc cvac, %0" :: "r"(ptr) : "memory");
}

int nx769j_cdc_observer_probe(void)
{
#ifdef NX769J_OBSERVER_USB_STATUS
    return nx769j_cdc_mailbox.magic==NX_EARLY_MAGIC && observer_active() &&
        nx_observer_usb_requested(nx769j_cdc_mailbox.pad);
#else
    return 0;
#endif
}

#ifdef NX769J_OBSERVER_USB_STATUS
static void observer_invalidate(const void *line)
{
    __asm__ volatile("dc ivac, %0\n\tdsb sy" :: "r"(line) : "memory");
}
static enum nx_usb_snapshot observer_snapshot(struct nx_observer_usb_status *out)
{
    struct nx_observer_usb_status value;
    uint64_t hz,now;
    if (!out || !nx769j_cdc_observer_probe()) return NX_USB_INVALID;
    enum nx_usb_snapshot result=nx_observer_usb_sample(&nx769j_cdc_mailbox.usb,&value,observer_invalidate);
    if (result!=NX_USB_CURRENT) return result;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));
    now=counter_ticks();
    if (!hz || hz>UINT32_MAX || !value.sample_ticks || value.sample_ticks>now ||
        now-value.sample_ticks>hz) return NX_USB_INVALID;
    *out=value;
    return NX_USB_CURRENT;
}
#ifdef NX769J_FAN_AUTO
enum nx_usb_snapshot nx769j_cdc_fan_sample(struct nx_observer_usb_status *out)
{
    return observer_snapshot(out);
}
#endif
#endif
int nx769j_cdc_observer_status(struct nx_observer_usb_status *out)
{
#ifdef NX769J_OBSERVER_USB_STATUS
    return observer_snapshot(out)==NX_USB_CURRENT;
#else
    (void)out;return 0;
#endif
}

/* Before thread_bootstrap the normal exception path may itself need a
 * current thread. Save VBAR only for an observed cold boot. No indirect
 * references are usable here until arm_slide_rebase_and_sign_image. */
unsigned long nx769j_early_vectors_begin(void)
{
    unsigned long original, vectors;
    if (!observer_active()) return 0;
    __asm__ volatile("mrs %0, vbar_el1\n"
                     "adrp %1, _nx769j_early_vectors@PAGE\n"
                     "add %1, %1, _nx769j_early_vectors@PAGEOFF\n"
                     "msr vbar_el1, %1\n"
                     "isb" : "=&r"(original), "=&r"(vectors) :: "memory");
    return original;
}

void nx769j_early_stage(unsigned stage)
{
    if (!observer_active() || stage >= 32) return;
    nx769j_cdc_mailbox.reached[stage] = 1;
    early_publish(&nx769j_cdc_mailbox.reached[stage]);
    barrier(NULL);
}

/* The observer reads uncached. Publish whole chunks before advancing head.
 * A nested console call must never wait on an interrupted producer. */
static void early_publish_locked(const char *src, unsigned size)
{
    struct nx_early_console *m = &nx769j_cdc_mailbox;
    while (size) {
        unsigned offset = m->head & (NX_EARLY_BYTES - 1);
        unsigned n = NX_EARLY_BYTES - offset;
        if (n > size) n = size;
        __builtin_memcpy(m->text + offset, src, n);
        for (unsigned i = offset & ~63u; i < offset + n; i += 64) early_publish(m->text + i);
        barrier(NULL);
        __atomic_store_n(&m->head, m->head + n, __ATOMIC_RELEASE);
        early_publish(&m->head);
        barrier(NULL);
        src += n;
        size -= n;
    }
}

static int early_console(const char *src, unsigned size)
{
    if (__atomic_exchange_n(&early_writer, 1, __ATOMIC_ACQUIRE)) return 0;
    early_publish_locked(src, size);
    __atomic_store_n(&early_writer, 0, __ATOMIC_RELEASE);
    return 1;
}

#if defined(NX769J_BOOT_PANEL) || defined(NX769J_OBSERVER_USB_STATUS)
#ifdef NX769J_OBSERVER_USB_STATUS
#if defined(NX769J_ORDERLY_EDL) && NX769J_ORDERLY_EDL
static thread_t nx_stop_owner(void);
#endif

/* The request alone can still fail validation. Only the admitted reboot
 * worker pauses previews. A returned reboot releases its ownership. */
static int preview_stopping(void)
{
#if defined(NX769J_ORDERLY_EDL) && NX769J_ORDERLY_EDL
    return nx_stop_owner() != THREAD_NULL;
#else
    return 0;
#endif
}

/* CPU1 publishes console_tail every 50 ms in the existing status line.
 * Only the preview worker calls this helper. Require two live publications
 * after startup or a session change. A stale tail overestimates occupancy.
 * A sample is usable for at most 100 ms. The worker may sleep 100 ms
 * when idle, so allow up to 250 ms between validated observations.
 * No invalidation, polling or waiting while the console writer is held. */
static int preview_credit(uint32_t *tail, uint64_t *expires, int *idle)
{
    static uint64_t previous;
    static uint32_t generation, sequence, last_tail;
    static int active, stable;
    const uint32_t required = NX_OBSERVER_USB_LIVE | NX_OBSERVER_USB_CONFIGURED |
        NX_OBSERVER_USB_DTR | NX_OBSERVER_USB_XNU_WD | NX_OBSERVER_USB_EDL;
    struct nx_observer_usb_status s;
    uint64_t hz;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));
    if (!nx769j_cdc_observer_status(&s) || !s.sample_ticks ||
        (s.state & required) != required || (s.state & NX_OBSERVER_USB_FAILED) || s.error) {
        previous = 0;
        return 0;
    }
    const uint64_t now = counter_ticks();
    if (now < s.sample_ticks || now - s.sample_ticks > hz / 10) {
        previous = 0;
        return 0;
    }
    if (!previous || s.rx_generation != generation || s.sample_ticks < previous ||
        s.sample_ticks - previous > hz / 4 || (uint32_t)(s.sequence - sequence) > UINT32_MAX / 2) {
        active = stable = 0;
    } else if (s.sample_ticks != previous || s.sequence != sequence || s.console_tail != last_tail) {
        active = s.sample_ticks > previous && s.sequence != sequence;
        stable = active && s.console_tail == last_tail && s.sample_ticks - previous >= hz / 20;
    }
    generation = s.rx_generation;
    sequence = s.sequence;
    previous = s.sample_ticks;
    last_tail = s.console_tail;
    *tail = s.console_tail;
    *expires = s.sample_ticks + hz / 10;
    *idle = stable;
    return active;
}
#endif

int nx769j_cdc_preview_row(const char *src, unsigned size);
int nx769j_cdc_preview_row(const char *src, unsigned size)
{
#ifdef NX769J_OBSERVER_USB_STATUS
    uint32_t tail;
    uint64_t expires;
    int idle;
    const unsigned limit = NX_EARLY_BYTES / 2;
    if (preview_stopping() || !src || size < 3 || size > limit || src[0] != '\n' || src[size - 1] != '\n' ||
        !preview_credit(&tail, &expires, &idle)) return 0;
    if (__atomic_exchange_n(&early_writer, 1, __ATOMIC_ACQUIRE)) return 0;
    /* The head includes concurrent console output since the snapshot.
     * Unsigned distance handles wrap and rejects a tail ahead of head. */
    const uint32_t head = __atomic_load_n(&nx769j_cdc_mailbox.head, __ATOMIC_RELAXED);
    /* XNU can publish a timestamped log one byte at a time. Defer the
     * preview until LF. If LF was lost, the row's leading LF may close
     * the fragment once CPU1 has drained it and stayed idle for 50 ms. */
    const int boundary = nx769j_cdc_mailbox.text[(head - 1u) & (NX_EARLY_BYTES - 1)] == '\n' ||
        (idle && head == tail);
    /* Stop can begin during credit sampling. A row already admitted here
     * may finish. Shutdown never waits on the writer or drains the ring. */
    const int accept = boundary && observer_active() && counter_ticks() <= expires &&
        head - tail <= limit - size && !preview_stopping();
    if (accept) early_publish_locked(src, size);
    __atomic_store_n(&early_writer, 0, __ATOMIC_RELEASE);
    return accept;
#else
    return observer_active() && early_console(src, size);
#endif
}
#endif
#endif

#ifdef NX769J_OBSERVER_USB_STATUS
#include "Nx769jObserverClient.inc"
#else
/* Producers can run before interrupts or USB, or while holding XNU console
 * locks. Reserve bytes first, then publish the contiguous chunk length. Only
 * the DWC3 poll owner releases them, after copying into the transport queue. */
#define CONSOLE_BYTES (128u * 1024u)
static char console_bytes[CONSOLE_BYTES];
static uint8_t console_chunks[CONSOLE_BYTES];
static unsigned console_head, console_tail, console_lost, console_disabled;
static unsigned panic_length, panic_sent;

void nx769j_cdc_console(const char *src, unsigned size)
{
    if (__atomic_load_n(&console_disabled, __ATOMIC_RELAXED)) return;
#ifdef NX769J_CDC_EARLY
    if (observer_active()) {
        if (!early_console(src, size)) __atomic_add_fetch(&early_busy, 1u, __ATOMIC_RELAXED);
        return;
    }
#endif
    while (size) {
        unsigned head = __atomic_load_n(&console_head, __ATOMIC_RELAXED);
        unsigned tail = __atomic_load_n(&console_tail, __ATOMIC_ACQUIRE);
        unsigned used = head - tail;
        if (used > CONSOLE_BYTES) continue; /* A newer reader passed this head. */
        if (used == CONSOLE_BYTES) {
            __atomic_fetch_add(&console_lost, size, __ATOMIC_RELAXED);
            return;
        }
        unsigned idx = head % CONSOLE_BYTES;
        unsigned n = size < UINT8_MAX ? size : UINT8_MAX;
        if (n > CONSOLE_BYTES - idx) n = CONSOLE_BYTES - idx;
        if (n > CONSOLE_BYTES - used) n = CONSOLE_BYTES - used;
        if (!__atomic_compare_exchange_n(&console_head, &head, head + n, 0,
                                         __ATOMIC_RELAXED, __ATOMIC_RELAXED)) continue;
        __builtin_memcpy(console_bytes + idx, src, n);
        __atomic_store_n(&console_chunks[idx], (uint8_t)n, __ATOMIC_RELEASE);
        size -= n;
        src += n;
    }
}

static void drain_console(void)
{
    if (!dwc3_ready(dev)) return;
    size_t room = DWC3_TX_BYTES - dwc3_queued(dev);
    /* Keep space for ACK and EDL replies even under continuous logging. */
    if (nx_wd_enabled(&watchdog)) {
        if (room <= 256) return;
        room -= 256;
    }
    unsigned tail = __atomic_load_n(&console_tail, __ATOMIC_RELAXED);
    while (room) {
        unsigned idx = tail % CONSOLE_BYTES;
        unsigned n = __atomic_load_n(&console_chunks[idx], __ATOMIC_ACQUIRE);
        if (!n) break;
        if (n > room) return;
        dwc3_queue(dev, console_bytes + idx, n);
        __atomic_store_n(&console_chunks[idx], 0, __ATOMIC_RELAXED);
        tail += n;
        __atomic_store_n(&console_tail, tail, __ATOMIC_RELEASE);
        room -= n;
    }
    if (room >= 64 && __atomic_load_n(&console_lost, __ATOMIC_RELAXED)) {
        char line[64];
        unsigned lost = __atomic_exchange_n(&console_lost, 0, __ATOMIC_RELAXED);
        int n = snprintf(line, sizeof(line), "\n[NX769J CDC dropped %u console bytes]\n", lost);
        dwc3_queue(dev, line, n);
        room -= n;
    }
    /* The renderer publishes its own first-panic buffer even if it interrupted
     * a producer mid-reservation. No console writer holds a USB lock. */
    unsigned length = __atomic_load_n(&panic_length, __ATOMIC_ACQUIRE);
    if (length && !panic_sent && room >= length + sizeof("\r\nNX769J panic: ") + 2) {
        dwc3_queue(dev, "\r\nNX769J panic: ", sizeof("\r\nNX769J panic: ") - 1);
        dwc3_queue(dev, nx769j_cdc_panic_text, length);
        dwc3_queue(dev, "\r\n", 2);
        panic_sent = 1;
    }
}

static int poll_console(void)
{
    drain_console();
    int rc = dwc3_poll(dev, 32);
    if (rc < 0) nx769j_cdc_stage = 0xb00 | (unsigned)(-rc);
    return rc;
}

/* Bootstrap owns the controller while these checkpoints are sampled. */
static void log_enumeration(const char *phase)
{
    struct dwc3_snapshot state;
    dwc3_snapshot(dev, &state);
    printf("NX769J CDC %s dsts=%x pending=%x events=%u last=%x setup=%x eps=%x rc=%d\n",
           phase, state.dsts, state.event_count, state.events, state.last_event,
           last_setup, state.active_endpoints, state.failed);
}

/* Only the current DWC3 poll owner accesses the wire state. */
#include "Nx769jShotWire.h"
#define SHOT_PREFIX "NX769J SHOT1 "
#if !defined(NX769J_CDC_EARLY) || defined(NX769J_CDC_LATE_FEATURES)
static uint8_t shot_record[NX_SHOT_RECORD_MAX]; /* lives until IN completion */
#endif
enum shot_phase { SHOT_IDLE, SHOT_REQUESTED, SHOT_SENDING };
struct shot_state {
    char line[sizeof(SHOT_PREFIX) - 1 + 8], token[9];
    enum shot_phase phase;
    unsigned used, discard, generation, offset;
    uint64_t overflow, progress, last_request;
    const uint8_t *rgb;
};
static struct shot_state shot;

static void shot_cancel(struct shot_state *s)
{
#if !defined(NX769J_CDC_EARLY) || defined(NX769J_CDC_LATE_FEATURES)
    if (s->phase != SHOT_IDLE) nx769j_shot_release();
#endif
    s->phase = SHOT_IDLE;
    s->rgb = NULL;
}

#if !defined(NX769J_CDC_EARLY) || defined(NX769J_CDC_LATE_FEATURES)
static void shot_byte(struct shot_state *s, uint8_t c)
{
    if (c != '\n') {
        if (s->used == sizeof(s->line) || c < 32 || c > 126) s->discard = 1;
        if (!s->discard) s->line[s->used++] = (char)c;
        return;
    }
    unsigned valid = !s->discard && s->used == sizeof(s->line) &&
        !__builtin_memcmp(s->line, SHOT_PREFIX, sizeof(SHOT_PREFIX) - 1);
    s->used = s->discard = 0;
    if (!valid || s->phase != SHOT_IDLE || s->rgb || dwc3_session_pending(dev)) return;
    const char *token = s->line + sizeof(SHOT_PREFIX) - 1;
    for (unsigned i = 0; i < 8; ++i)
        if (!(token[i] >= '0' && token[i] <= '9') && !(token[i] >= 'a' && token[i] <= 'f')) return;
    uint64_t now = counter_ticks();
    if (now - s->last_request < counter_hz) return;
    __builtin_memcpy(s->token, token, 8);
    s->last_request = s->progress = now;
    s->offset = 0;
    s->phase = nx769j_shot_request() ? SHOT_REQUESTED : SHOT_SENDING;
    if (s->phase == SHOT_SENDING)
        printf("NX769J SHOT %s request refused state %u retired %llu\n", s->token,
               nx769j_shot_state(), nx769j_shot_frames());
}

#endif
static void shot_session(struct shot_state *s)
{
    unsigned generation = dwc3_rx_generation(dev);
    uint64_t overflow = dwc3_rx_overflow(dev);
    if (!dwc3_ready(dev) || generation != s->generation || overflow != s->overflow) {
        shot_cancel(s);
        s->used = 0;
        s->discard = overflow != s->overflow;
        s->generation = generation;
        s->overflow = overflow;
    }
}

#if !defined(NX769J_CDC_EARLY) || defined(NX769J_CDC_LATE_FEATURES)
static void shot_send(struct shot_state *s)
{
    if (!dwc3_ready(dev)) return;
    if (s->phase == SHOT_REQUESTED) {
        s->rgb = nx769j_shot_result();
        if (!s->rgb && counter_ticks() - s->progress < 2 * counter_hz) return;
        s->phase = SHOT_SENDING; /* NOTREADY if the display worker never ran */
    }
    if (s->phase != SHOT_SENDING) return;
    if (counter_ticks() - s->progress > 15 * counter_hz) { shot_cancel(s); return; }
    if (dwc3_session_pending(dev)) return;
    if (!s->rgb) {
        printf("NX769J SHOT %s no frame state %u retired %llu\n", s->token,
               nx769j_shot_state(), nx769j_shot_frames());
        int h = snprintf((char *)shot_record, sizeof(shot_record), "\r\nNXSHOT1 %s NOTREADY\r\n", s->token);
        dwc3_session_offer(dev, shot_record, (size_t)h);
        shot_cancel(s);
        return;
    }
    unsigned len = NX_SHOT_BYTES - s->offset;
    if (len > NX_SHOT_CHUNK) len = NX_SHOT_CHUNK;
    const uint8_t *src = s->rgb + s->offset;
    unsigned size = nx_shot_encode(shot_record, s->token, s->offset, src, len);
    if (dwc3_session_offer(dev, shot_record, size)) {
        s->offset += len;
        s->progress = counter_ticks();
        if (s->offset == NX_SHOT_BYTES) shot_cancel(s);
    }
}

#endif
/* A host that asks and then stops talking must not strand the console. The
 * idle window is short because one request line is all the exchange needs, and
 * the absolute cap keeps a wedged handshake from holding the controller. */
#define EDL_REQUEST_IDLE_SECONDS 5
#define EDL_WINDOW_MAX_SECONDS 30
static void edl_console(unsigned idle_seconds);

static void feed_byte(uint8_t byte)
{
    if (!nx_wd_enabled(&watchdog) || !nx_wd_byte(&feed_line, byte)) return;
    char reply[] = "\r\nNX769J WD ACK 00000000\r\n";
    if (DWC3_TX_BYTES - dwc3_queued(dev) < sizeof(reply) - 1 ||
        !nx_wd_feed(&watchdog, counter_ticks(), counter_hz)) return;
    __builtin_memcpy(reply + sizeof("\r\nNX769J WD ACK ") - 1, feed_line.token, NX_WD_TOKEN);
    dwc3_queue(dev, reply, sizeof(reply) - 1);
}

/* The normal console is not a command interpreter: it recognises only the EDL
 * request line, and the worker hands the controller over when it sees it. */
static void edl_byte(uint8_t c)
{
    if (nx_edl_request_byte(&edl_line, c)) __atomic_store_n(&edl_wanted, 1, __ATOMIC_RELEASE);
}

static void reset_input(void)
{
    shot_cancel(&shot);
    shot.used = shot.discard = 0;
#ifndef NX769J_CDC_EARLY
    key_used = key_dropped = 0;
    key_line[0] = 0;
#endif
    feed_line = (struct nx_wd_line){0};
    nx_edl_request_reset(&edl_line);
    __atomic_store_n(&edl_wanted, 0, __ATOMIC_RELEASE);
}

/* Only the poll owner may stop DMA or rebuild the event ring. A restarted
 * controller is not proof of a live host and does not extend the lease. */
static int cdc_rearm(int rc)
{
    struct dwc3_snapshot state;
    dwc3_snapshot(dev, &state);
    printf("NX769J CDC stall rc=%d failed=%d cfg=%u dtr=%u queued=%u completed=%llu\n",
           rc, state.failed, state.configured, state.dtr, state.queued, dwc3_tx_completed(dev));
    __atomic_fetch_add(&cdc_stalls, 1, __ATOMIC_RELAXED);
    reset_input();
    tx_watch = (struct nx_tx_watch){0};
    for (unsigned attempt = 0; attempt < GUARD_REARM_TRIES; attempt++) {
        rc = dwc3_restart(dev);
        if (!rc) {
            __atomic_fetch_add(&cdc_rearms, 1, __ATOMIC_RELAXED);
            nx769j_cdc_stage = 0xc00 | attempt;
            printf("NX769J CDC restarted attempt=%u; waiting for host\n", attempt + 1);
            return 1;
        }
        IOSleep(250);
    }
    nx769j_cdc_stage = 0xcff;
    printf("NX769J CDC restart failed rc=%d\n", rc);
    return 0;
}

#ifndef NX769J_CDC_EARLY
/* "NX769J KEY <key> <0|1>" and "NX769J SPMI ..." on their own lines. */
static void key_command(void)
{
	static const char prefix[] = "NX769J KEY ";
	static const char spmi[] = "NX769J SPMI ";
	static const char batt[] = "NX769J BATT ";
	char *p = key_line;
	if (key_dropped || !key_used) {
		return;
	}
	if (key_used >= sizeof(spmi) - 1 && !__builtin_memcmp(p, spmi, sizeof(spmi) - 1)) {
		nx769j_spmi_command(key_line + sizeof(spmi) - 1);
		return;
	}
	if (key_used >= sizeof(batt) - 1 && !__builtin_memcmp(p, batt, sizeof(batt) - 1)) {
		if (Nx769jBatteryCommand != NULL) {
			Nx769jBatteryCommand(key_line + sizeof(batt) - 1);
		} else {
			printf("NX769J BATT is not linked into this kernel\n");
		}
		return;
	}
	if (key_used < sizeof(prefix) - 1 + 3 || __builtin_memcmp(p, prefix, sizeof(prefix) - 1)) {
		return;
	}
	p += sizeof(prefix) - 1;
	int key = p[0] - '0', down = p[2] - '0';
	if (p[0] < '0' || p[0] > '9' || p[1] != ' ' || (p[2] != '0' && p[2] != '1')) {
		printf("NX769J KEY unparsed %s\n", key_line);
		return;
	}
	printf("NX769J KEY inject %d %d\n", key, down);
	nx769j_keys_inject(key, down);
}

static void key_byte(uint8_t c)
{
	if (c == '\r') return;
	if (c != '\n') {
		if (key_used < sizeof(key_line) - 1) {
			key_line[key_used++] = (char)c;
			key_line[key_used] = 0;
		} else {
			key_dropped = 1;
		}
		return;
	}
	key_command();
	key_used = 0;
	key_dropped = 0;
}

#endif
static void worker(void *unused, wait_result_t result)
{
    uint64_t last_drop = 0;
    while (__atomic_load_n(&active, __ATOMIC_ACQUIRE)) {
        if (!__atomic_exchange_n(&busy, 1, __ATOMIC_ACQUIRE)) {
            int rc = poll_console();
            unsigned pending = dwc3_ready(dev) && (dwc3_queued(dev) || dwc3_session_pending(dev));
            if (rc < 0 || nx_tx_stalled(&tx_watch, counter_ticks(), counter_hz,
                                        pending, dwc3_tx_completed(dev))) {
                int restarted = cdc_rearm(rc);
                __atomic_store_n(&busy, 0, __ATOMIC_RELEASE);
                IOSleep(restarted ? 2 : 2000);
                continue;
            }
            /* Console input is consumed whenever any console feature is on.
             * Gating it on the frame and EDL requests alone left a host that
             * wrote a debug line with no reader, and the OUT endpoint then
             * wedged for the rest of the boot. */
            if (!__atomic_load_n(&panic_length, __ATOMIC_ACQUIRE)) {
                uint8_t bytes[64];
                if (shot.generation != dwc3_rx_generation(dev) || shot.overflow != dwc3_rx_overflow(dev))
                    reset_input();
                shot_session(&shot);
                /* At most three complete FEED lines in one 64-byte read. */
                size_t n = nx_wd_enabled(&watchdog) && DWC3_TX_BYTES - dwc3_queued(dev) < 128 ?
                    0 : dwc3_read(dev, bytes, sizeof(bytes));
                __atomic_fetch_add(&cdc_rx_bytes, (uint32_t)n, __ATOMIC_RELAXED);
                for (size_t i = 0; dwc3_ready(dev) && i < n; ++i) {
                    feed_byte(bytes[i]);
                    if (shot_enabled) shot_byte(&shot, bytes[i]);
                    if (edl_request) edl_byte(bytes[i]);
                }
#if !defined(NX769J_CDC_EARLY) || defined(NX769J_CDC_LATE_FEATURES)
                if (shot_enabled) shot_send(&shot);
#endif
            }
            /* The worker already owns the controller, so the request goes to the
             * same exchange the panic screen uses. It returns if the host stops
             * talking, and that leaves the system running. */
            if (__atomic_load_n(&edl_wanted, __ATOMIC_ACQUIRE) && edl_request &&
                !__atomic_load_n(&panic_length, __ATOMIC_ACQUIRE)) {
                __atomic_store_n(&edl_wanted, 0, __ATOMIC_RELEASE);
                nx_edl_request_reset(&edl_line);
                edl_console(EDL_REQUEST_IDLE_SECONDS);
            }
            uint64_t dropped = dwc3_dropped(dev);
            uint64_t now = counter_ticks();
            if (dropped != last_drop) {
                if (dropped - last_drop > 4096 &&
                    now - cdc_last_drop_log > (uint64_t)GUARD_DROP_LOG_SECONDS * counter_hz) {
                    cdc_last_drop_log = now;
                    printf("NX769J CDC host is slow: dropped %llu bytes\n", (unsigned long long)dropped);
                }
                last_drop = dropped;
                __atomic_store_n(&cdc_dropped, dropped, __ATOMIC_RELEASE);
            }
            __atomic_store_n(&busy, 0, __ATOMIC_RELEASE);
        }
        IOSleep(2);
    }
    thread_terminate(current_thread());
}

/* A successful reset never returns. Complete the bulk IN transfer for its
 * call record while the panic loop still owns the USB controller. A missing
 * reader must not hold up a reset or a download-mode restoration. */
static void edl_trace_call(uint32_t fid, uint64_t arg1)
{
    char line[] = "\r\nNX769J EDL CALL 0000000000000000 0000000000000000\r\n";
    nx_edl_hex(line + sizeof("\r\nNX769J EDL CALL ") - 1, fid);
    nx_edl_hex(line + sizeof("\r\nNX769J EDL CALL 0000000000000000 ") - 1, arg1);
    dwc3_queue(dev, line, sizeof(line) - 1);
    uint64_t start = counter_ticks();
    while (dwc3_ready(dev) && dwc3_queued(dev) && counter_ticks() - start < counter_hz / 4) {
        if (dwc3_poll(dev, 32) < 0) break;
        delay_us(NULL, 100);
    }
}

#include "Nx769jEdlSmc.h"

static const char *reset_to_edl(nx_edl_call call)
{
    if (!nx_wd_claim(&watchdog)) return "RESET IN PROGRESS";
    const char *failure = nx_edl_reset(call);
    nx_wd_release(&watchdog);
    return failure;
}

/* Never acquire busy, wait for a USB reply, or fall back to a normal restart.
 * If firmware returns, nx_edl_reset has attempted to restore the old cookie. */
static void watchdog_check(void)
{
    static uint64_t retry_at;
    uint64_t now = counter_ticks();
    if (!nx_wd_expired(&watchdog, now)) return;
    uint64_t retry = __atomic_load_n(&retry_at, __ATOMIC_ACQUIRE);
    if (now < retry || !__atomic_compare_exchange_n(&retry_at, &retry, now + 5 * counter_hz,
                                                    0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return;
    nx769j_cdc_stage = 0xe01;
    const char *failure = reset_to_edl(edl_smc_quiet);
    nx769j_cdc_stage = 0xeff;
    static const char prefix[] = "\r\nNX769J WD EDL ERROR ";
    nx769j_cdc_console(prefix, sizeof(prefix) - 1);
    nx769j_cdc_console(failure, (unsigned)__builtin_strlen(failure));
    nx769j_cdc_console("\r\n", 2);
}

static void watchdog_worker(void *unused, wait_result_t result)
{
    for (;;) {
        watchdog_check();
        IOSleep(200);
    }
}

/* Called with exclusive controller ownership. USB reset, DTR drop or lost
 * bytes invalidate the exchange. EDL takes priority over an opt-in display request.
 * idle_seconds 0 keeps the console until the controller dies, which is what the
 * panic screen wants; a normal-boot request returns to the worker when the host
 * stops talking. */
static void edl_console(unsigned idle_seconds)
{
    struct nx_edl_input input = {0};
    uint8_t bytes[64];
    uint32_t generation = dwc3_rx_generation(dev);
    uint64_t overflow = dwc3_rx_overflow(dev), offered = 0;
    uint64_t idle_deadline = idle_seconds ? counter_ticks() + idle_seconds * counter_hz : 0;
    uint64_t window_deadline = idle_seconds ? counter_ticks() + (uint64_t)EDL_WINDOW_MAX_SECONDS * counter_hz : 0;
    int pending = 0;
    reset_input();
    while (dwc3_read(dev, bytes, sizeof(bytes))) {} /* Discard pre-panic data. */
    while (poll_console() >= 0) {
        if (nx_wd_enabled(&watchdog)) watchdog_check();
#if !defined(NX769J_CDC_EARLY) || defined(NX769J_CDC_LATE_FEATURES)
        if (shot_enabled) shot_session(&shot);
#endif
        if (!dwc3_ready(dev) || generation != dwc3_rx_generation(dev) || overflow != dwc3_rx_overflow(dev)) {
            input = (struct nx_edl_input){0};
            feed_line = (struct nx_wd_line){0};
            pending = 0;
            generation = dwc3_rx_generation(dev);
            overflow = dwc3_rx_overflow(dev);
            while (dwc3_read(dev, bytes, sizeof(bytes))) {}
        } else if (pending && !dwc3_queued(dev)) {
            const char *failure = reset_to_edl(edl_smc);
            dwc3_queue(dev, "\r\nNX769J EDL ERROR ", sizeof("\r\nNX769J EDL ERROR ") - 1);
            dwc3_queue(dev, failure, __builtin_strlen(failure));
            dwc3_queue(dev, "\r\n", 2);
            pending = 0;
        } else if (!pending && DWC3_TX_BYTES - dwc3_queued(dev) >= 128) {
            if (input.challenge && counter_ticks() - offered > counter_hz * 15) input.challenge = 0;
            size_t count = dwc3_read(dev, bytes, sizeof(bytes));
            if (count && idle_seconds) idle_deadline = counter_ticks() + (uint64_t)idle_seconds * counter_hz;
            for (size_t i = 0; i < count; i++) {
                if (!input.challenge) feed_byte(bytes[i]);
#if !defined(NX769J_CDC_EARLY) || defined(NX769J_CDC_LATE_FEATURES)
                if (shot_enabled && !input.challenge) shot_byte(&shot, bytes[i]);
#endif
                enum nx_edl_request request = nx_edl_byte(&input, bytes[i]);
                if (request == NX_EDL_PREPARE) {
#if !defined(NX769J_CDC_EARLY) || defined(NX769J_CDC_LATE_FEATURES)
                    if (shot_enabled) { shot_cancel(&shot); shot.used = shot.discard = 0; }
#endif
                    char line[] = "\r\nNX769J EDL READY 0000000000000000\r\n";
                    if (!input.challenge) {
                        offered = counter_ticks();
                        input.challenge = offered | 1;
                    }
                    nx_edl_hex(line + sizeof("\r\nNX769J EDL READY ") - 1, input.challenge);
                    dwc3_queue(dev, line, sizeof(line) - 1);
                } else if (request == NX_EDL_GO) {
                    dwc3_queue(dev, "\r\nNX769J EDL REQUESTED\r\n", sizeof("\r\nNX769J EDL REQUESTED\r\n") - 1);
                    pending = 1;
                    break;
                }
            }
        }
#if !defined(NX769J_CDC_EARLY) || defined(NX769J_CDC_LATE_FEATURES)
        if (shot_enabled && !pending && !input.challenge) shot_send(&shot);
#endif
        if (window_deadline && counter_ticks() > window_deadline) {
            printf("NX769J CDC EDL window expired after %d s\n", EDL_WINDOW_MAX_SECONDS);
            return;
        }
        if (idle_deadline && !pending && counter_ticks() > idle_deadline) return;
        delay_us(NULL, 100);
    }
}

/* Console health for the heartbeat. Counters are written by the worker and
 * read from another thread, so everything crosses a release/acquire pair. */
void nx769j_cdc_stats(uint32_t *rx, uint64_t *dropped, uint32_t *stalls, uint32_t *rearms)
{
    if (rx) *rx = __atomic_load_n(&cdc_rx_bytes, __ATOMIC_ACQUIRE);
    if (dropped) *dropped = __atomic_load_n(&cdc_dropped, __ATOMIC_ACQUIRE);
    if (stalls) *stalls = __atomic_load_n(&cdc_stalls, __ATOMIC_ACQUIRE);
    if (rearms) *rearms = __atomic_load_n(&cdc_rearms, __ATOMIC_ACQUIRE);
}

/* Other CPUs may already be parked. Keep the deadline live on the panic CPU
 * even when the interrupted worker still owns busy or USB never came up. */
void nx769j_cdc_panic_wait(void)
{
#ifdef NX769J_CDC_EARLY
    if (observer_active()) {
        nx769j_early_stage(30);
#ifdef NX769J_BOOT_PANEL
        nx769j_panel_panic();
#endif
        for (;;) __asm__ volatile("wfe");
    }
#endif
    if (!nx_wd_enabled(&watchdog)) return;
    if (__atomic_load_n(&active, __ATOMIC_ACQUIRE) &&
        !__atomic_exchange_n(&busy, 1, __ATOMIC_ACQUIRE)) {
        edl_console(0);
        __atomic_store_n(&busy, 0, __ATOMIC_RELEASE);
    }
    for (;;) {
        watchdog_check();
        delay_us(NULL, 1000);
    }
}

/* Called by the panic screen after it has rendered the message and frames.
 * Never wait for a lock held on an interrupted CPU or allocate in this path. */
void nx769j_cdc_panic(const char *message, unsigned length)
{
    uint64_t deadline;
    if (message != nx769j_cdc_panic_text || !length || length > sizeof(nx769j_cdc_panic_text)) return;
    __atomic_store_n(&panic_length, length, __ATOMIC_RELEASE);
    nx769j_cdc_panic_wait();
    if (!__atomic_load_n(&active, __ATOMIC_ACQUIRE)) return;
    clock_interval_to_deadline(5, NSEC_PER_SEC, &deadline);
    do {
        if (!__atomic_exchange_n(&busy, 1, __ATOMIC_ACQUIRE)) {
            if (panic_edl) {
                edl_console(0);
                __atomic_store_n(&busy, 0, __ATOMIC_RELEASE);
                return;
            }
            int rc = poll_console();
            __atomic_store_n(&busy, 0, __ATOMIC_RELEASE);
            if (rc < 0) break;
        }
        delay_us(NULL, 100);
    } while (mach_absolute_time() < deadline);
}

void nx769j_cdc_start(void)
{
#ifdef NX769J_CDC_EARLY
    if (observer_active()) {
        static const char marker[] = "NX769J XNU " NX769J_CDC_BUILD " kernel_bootstrap_thread irqs on\r\n";
        nx769j_early_stage(18);
        nx769j_cdc_console(marker, sizeof(marker) - 1);
#ifdef NX769J_BOOT_PANEL
        nx769j_panel_start();
#endif
        return; /* The observer remains the only DMA, USB and EDL owner. */
    }
#endif
    thread_t thread;
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("nx769j-cdc", &enabled, sizeof(enabled)) || enabled != 1) {
        __atomic_store_n(&console_disabled, 1, __ATOMIC_RELAXED);
        return;
    }
    PE_parse_boot_argn("nx769j-fw", &nx769j_cdc_fw, sizeof(nx769j_cdc_fw));
    nx769j_cdc_stage = 0x100;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(counter_hz));
    if (!counter_hz || counter_hz > UINT32_MAX) return;
    unsigned wd = 0;
    PE_parse_boot_argn("nx769j-cdc-wd", &wd, sizeof(wd));
    if (wd == 1) {
        nx_wd_arm(&watchdog, counter_ticks(), counter_hz);
        if (kernel_thread_start(watchdog_worker, NULL, &thread) != KERN_SUCCESS) {
            nx769j_cdc_stage = 0xe02;
            __atomic_store_n(&watchdog.deadline, NX_WD_EXPIRED, __ATOMIC_RELEASE);
            nx769j_cdc_panic_wait();
            return;
        }
        thread_deallocate(thread);
        printf("NX769J WD armed boot=%u feed=%u\n", NX_WD_BOOT_SECONDS, NX_WD_FEED_SECONDS);
    }
    PE_parse_boot_argn("nx769j-panic-edl", &panic_edl, sizeof(panic_edl));
    panic_edl = panic_edl == 1;
    PE_parse_boot_argn("nx769j-edl-request", &edl_request, sizeof(edl_request));
    edl_request = edl_request == 1 || panic_edl || wd == 1;
    /* A recovery boot: the menu passes this so the board requests download mode
     * through the SCM path this file already uses, rather than firmware trying an
     * SMC the secure monitor does not answer from DXE. Quiet: the controller is
     * not up yet, so nothing may touch it. */
    {
        unsigned edl_now = 0;
        PE_parse_boot_argn("nx769j-edl", &edl_now, sizeof(edl_now));
        if (edl_now == 1) {
            nx769j_cdc_stage = 0xe00;
            const char *failure = reset_to_edl(edl_smc_quiet);
            printf("NX769J EDL boot request: %s\n", failure);
            nx769j_cdc_stage = 0xe01;
        }
    }
    PE_parse_boot_argn("nx769j-shot", &shot_enabled, sizeof(shot_enabled));
    shot_enabled = shot_enabled == 1;
    if (!start_controller()) return;
    static const char marker[] = "NX769J XNU " NX769J_CDC_BUILD " kernel_bootstrap_thread irqs on\r\n";
    nx769j_cdc_console(marker, sizeof(marker) - 1);
    /* The early CDC build still needs the IOPMPowerSource service. The PMIC
     * sampler publishes the first reading independently of the ADSP handoff. */
    if (Nx769jBatteryBoot != NULL) {
        Nx769jBatteryBoot();
    }
    /* Service EP0 before AMFI can park this CPU. Hand over to the worker once
     * the host has consumed the marker or the twelve-second window expires. */
    log_enumeration("poll begin");
    uint64_t start = counter_ticks();
    int sampled = 0;
    while (counter_ticks() - start < 12 * counter_hz) {
        if (poll_console() < 0) {
            log_enumeration("poll failed");
            break; /* The worker owns retries; the original lease still applies. */
        }
        if (nx_wd_enabled(&watchdog) && dwc3_ready(dev) && dwc3_rx_pending(dev)) break;
        if (!sampled && counter_ticks() - start >= counter_hz) {
            sampled = 1;
            log_enumeration("poll 1s");
        }
        if (dwc3_ready(dev) && !dwc3_queued(dev) &&
            __atomic_load_n(&console_head, __ATOMIC_RELAXED) == __atomic_load_n(&console_tail, __ATOMIC_RELAXED)) {
            nx769j_cdc_stage = 0xa01;
            break;
        }
        delay_us(NULL, 250);
    }
    log_enumeration("poll end");
    __atomic_store_n(&active, 1, __ATOMIC_RELEASE);
    if (kernel_thread_start(worker, NULL, &thread) == KERN_SUCCESS) {
        thread_deallocate(thread);
        printf("NX769J CDC worker started\n");
    }
    else { nx769j_cdc_stage = 0x700; __atomic_store_n(&active, 0, __ATOMIC_RELEASE); dwc3_stop(dev); }
}
#endif /* native observer client / legacy controller worker */
