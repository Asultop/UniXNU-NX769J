/* SPDX-License-Identifier: MIT */
/* Physical monitor for the single-CPU DEVELOPMENT boot. No EFI, scheduler,
 * PAC fixups or allocator. The only USB writer runs here until reset. */
#include "Handoff.h"
#define NX769J_OBSERVER_USB_STATUS 1
#include "Nx769jEarlyConsole.h"
#include "Nx769jSwipe.h"
#ifdef NX769J_FAN_AUTO
#include "Nx769jFanCutoff.h"
#endif
#ifdef NX769J_DUAL_CDC
#include "Nx769jHotStream.h"
#endif
#include "Nx769jCdcWatchdog.h"
#include "Nx769jEdl.h"
#define NX769J_CDC_BUILD "24A446"
#define nx_cdc_map(pa, size) ((uintptr_t)(pa))
#define nx_cdc_pa(pa) (pa)
#define NX_USB_LOG(...) ((void)0)
#include "Nx769jCdcHardware.h"

_Static_assert(NX_DIAG_COOKIE == NX_EARLY_OWNER, "owner ABI");
static const char nx_stop_abi[] __attribute__((used,retain)) = "NX769J OBSERVER STOP NST2 10180";
_Static_assert(sizeof(struct nx_diag_handoff) <= NX_DIAG_HEADER, "header extent");

/* Compiler-generated struct copies must also work with alignment checks on. */
void *memcpy(void *dst, const void *src, size_t n)
{
    uint8_t *d = dst;
    const uint8_t *s = src;
    while (n--) *d++ = *s++;
    return dst;
}

void *memset(void *dst, int value, size_t n)
{
    uint8_t *d = dst;
    while (n--) *d++ = (uint8_t)value;
    return dst;
}

int memcmp(const void *a, const void *b, size_t n)
{
    const uint8_t *x = a, *y = b;
    for (size_t i = 0; i < n; ++i) if (x[i] != y[i]) return x[i] - y[i];
    return 0;
}

static void emit(const char *str)
{
    size_t n = 0;
    while (str[n]) ++n;
    dwc3_queue(dev, str, n);
}

static void number(const char *name, uint64_t value)
{
    char hex[16];
    nx_edl_hex(hex, value);
    emit(name);
    dwc3_queue(dev, hex, sizeof(hex));
}

static void edl_trace_call(uint32_t fid, uint64_t arg)
{
    number("\r\nNX769J EDL CALL ", fid);
    number(" ", arg);
    emit("\r\n");
    uint64_t until = counter_ticks() + counter_hz / 8;
    while (dwc3_ready(dev) && dwc3_queued(dev) && counter_ticks() < until)
        if (dwc3_poll(dev, 32) < 0) break;
}
#include "Nx769jEdlSmc.h"

static const char *checkpoint(unsigned i)
{
    switch (i) {
    case 1: return "DarwinEnter cache flush";
    case 2: return "DarwinEnter MMU off, branching";
    case 3: return "start_first_cpu";
    case 4: return "low vectors";
    case 5: return "kernel base";
    case 6: return "bootstrap tables ready";
    case 7: return "TCR installed";
    case 8: return "TTBR installed";
    case 9: return "enabling MMU";
    case 10: return "MMU enabled";
    case 11: return "return to arm_init";
    case 12: return "arm_init";
    case 13: return "image rebased";
    case 14: return "early platform ready";
    case 15: return "kernel_startup_bootstrap returned";
    case 16: return "arm_vm_init returned";
    case 17: return "platform ready";
    case 18: return "kernel_bootstrap_thread";
    case 19: return "static_if_init";
    case 20: return "static_if keys linked";
    case 21: return "static_if initializers complete";
    case 22: return "arm_static_if_init returned";
    case 23: return "boot arguments copied";
    case 24: return "cpu_data_init returned";
    case 25: return "default ROP key ready";
    case 26: return "default JOP key ready";
    case 27: return "SecureDTInit returned";
    case 28: return "pe_identify_machine returned";
    case 29: return "bootstrap tables exhausted";
    case 30: return "panic";
    case 31: return "early exception";
    default: return "unknown";
    }
}

static uint32_t seen, tail;
static uint32_t rx_processed;
static unsigned kernel_watchdog;
static void publish_usb(volatile struct nx_early_console *m,uint64_t now,int live,int32_t error)
{
    if (!nx_observer_usb_requested(m->pad)) return; // Old kernel: do not touch the extension.
    struct nx_observer_usb_status value={0},*s=&value;
    struct dwc3_snapshot snapshot={0};
    if (live) dwc3_snapshot(dev,&snapshot);
    s->magic=NX_OBSERVER_USB_MAGIC;
    s->state=(live ? NX_OBSERVER_USB_LIVE:0) |
        (snapshot.configured ? NX_OBSERVER_USB_CONFIGURED:0) |
        (snapshot.dtr ? NX_OBSERVER_USB_DTR:0) | NX_OBSERVER_USB_EDL |
        (kernel_watchdog ? NX_OBSERVER_USB_XNU_WD:0) |
        (error || snapshot.failed ? NX_OBSERVER_USB_FAILED:0);
    s->rx_generation=snapshot.rx_generation;
    s->sample_ticks=now;
    s->tx_completed=live ? dwc3_tx_completed(dev):0;
    s->console_tail=tail;s->rx_processed=rx_processed;
    s->error=error ? error:snapshot.failed;
    s->kernel_heartbeat=m->heartbeat;s->peak_dC=m->peak_dC;s->thermal_flags=m->thermal_flags;
    (void)nx_observer_usb_publish(&m->usb,s,barrier);
}
/* One CPU1 writer. Hold 512 bytes in the TX queue for control replies. */
static void text_block(volatile struct nx_early_console *m, uint32_t count)
{
    uint8_t block[512];
    if (count > sizeof(block)) count = sizeof(block);
    if (!count || dwc3_queued(dev) > DWC3_TX_BYTES - sizeof(block) - 512) return;
    for (unsigned i = 0; i < count; ++i) block[i] = m->text[(tail + i) & (NX_EARLY_BYTES - 1)];
    barrier(NULL);
    if (m->head - tail <= NX_EARLY_BYTES) tail += (unsigned)dwc3_queue(dev, block, count);
}

static void report(volatile struct nx_early_console *m)
{
    /* The first host attachment may follow all of the checkpoints. Keep
     * the original ABI numbers but replay them in cold-boot order. */
    static const uint8_t order[] = {
        1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13,
        19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 14, 15, 16, 17, 18, 29, 30, 31
    };
    for (unsigned n = 0; n < sizeof(order); ++n) {
        unsigned i = order[n];
        if ((seen & (1u << i)) || !m->reached[i]) continue;
        if (dwc3_queued(dev) > DWC3_TX_BYTES - 512) return;
        seen |= 1u << i;
        emit("\r\nNX769J EARLY ");
        emit(checkpoint(i));
        if (i == 31) {
            barrier(NULL);
            number(" ESR=0x", m->esr);
            number(" ELR=0x", m->elr);
            number(" FAR=0x", m->far);
            number(" LR=0x", m->lr);
            number(" X0=0x", m->x0);
            number(" X1=0x", m->x1);
        }
        emit("\r\n");
    }
    uint32_t head = m->head;
    barrier(NULL);
    uint32_t count = head - tail;
    if (count > NX_EARLY_BYTES) {
        /* The sole queue writer must preserve this boundary. Withhold
         * tail credit until the entire gap marker fits. A later poll
         * includes any further overwrites in the same loss count. */
        char gap[] = "\r\nNX769J EARLY dropped=0x0000000000000000\r\n";
        const unsigned bytes = sizeof(gap) - 1;
        if (dwc3_queued(dev) > DWC3_TX_BYTES - bytes) return;
        nx_edl_hex(gap + bytes - 2 - 16, count - NX_EARLY_BYTES);
        if (dwc3_queue(dev, gap, bytes) != bytes) return;
        tail = head - NX_EARLY_BYTES;
        count = NX_EARLY_BYTES;
    }
    text_block(m, count);
}

/* A matching quiesce acknowledgement can arrive in the same poll as
 * the last GPU and UFS lines. Pending reset stops ordinary reporting.
 * Copy only a small stable snapshot if it fits now. Never wait for USB,
 * consume the reply reserve, or chase another producer during shutdown. */
static void orderly_tail(volatile struct nx_early_console *m)
{
    const uint32_t end = m->head;
    barrier(NULL);
    const uint32_t bytes = end - tail;
    if (!bytes || bytes > 4096) return;
    const unsigned room = (bytes + 511u) & ~511u;
    if (dwc3_queued(dev) > DWC3_TX_BYTES - room - 512) return;
    for (unsigned i = 0; i < room && tail != end; i += 512) {
        const uint32_t before = tail;
        text_block(m, end - before);
        if (tail == before) break;
    }
}

/* Single poll owner. No exclusive stores to device memory with SCTLR.M=0. */
static uint64_t deadline, offered;
static struct nx_wd_line feed;
static struct nx_edl_input edl;
static unsigned pending;
static uint64_t orderly_token;
static struct nx_swipe_line swipe;
#ifdef NX769J_FAN_AUTO
static void fan_before_reset(volatile struct nx_early_console *m)
{
    if (!kernel_watchdog || !nx_observer_usb_requested(m->pad) || !nx_fan_armed(m->pad)) return;
    // SM8650 TLMM 0x0f100000 + GPIO173 * 0x1000. Never touch another pin.
    int state = nx_fan_cutoff((volatile uint32_t *)(uintptr_t)0x0f1ad000);
    if (state > 0) emit("\r\nNX769J FAN observer cutoff=1\r\n");
}
#endif
static void publish_swipe(volatile struct nx_early_console *m, uint64_t word)
{
    /* Never write beyond the original console prefix on a legacy kernel.
     * Only a live diagnostic Goodix worker advertises this extra cache line. */
    if (kernel_watchdog && m->swipe_ready == NX_SWIPE_MAGIC && !m->reached[30] && !m->reached[31]) {
        barrier(NULL);
        m->swipe_command = word;
        barrier(NULL);
    }
}
static void input(volatile struct nx_early_console *m, uint8_t byte)
{
    uint64_t now = counter_ticks();
    if (edl.challenge && now - offered >= 15 * counter_hz) edl.challenge = 0;
    if (!edl.challenge && !orderly_token) {
        uint64_t word = nx_swipe_byte(&swipe, byte, now);
        if (word) publish_swipe(m, word);
    }
    if (!kernel_watchdog && nx_wd_byte(&feed, byte) && !edl.challenge && now < deadline &&
        DWC3_TX_BYTES - dwc3_queued(dev) >= 128) {
        deadline = now + NX_WD_FEED_SECONDS * counter_hz;
        emit("\r\nNX769J WD ACK ");
        dwc3_queue(dev, feed.token, NX_WD_TOKEN);
        emit("\r\n");
    }
    const uint64_t challenge = edl.challenge;
    switch (nx_edl_byte(&edl, byte)) {
    case NX_EDL_PREPARE:
        publish_swipe(m, nx_swipe_word(0, NX_SWIPE_CANCEL, now));
        if (!edl.challenge) { offered = now; edl.challenge = now | 1; }
        number("\r\nNX769J EDL READY ", edl.challenge);
        emit("\r\n");
        break;
    case NX_EDL_GO:
        emit("\r\nNX769J EDL REQUESTED\r\n");
        pending = 1;
        break;
    case NX_EDL_ORDERLY: {
        // Inspect only fields in the original prefix before touching a
        // command word. NST1 delegates its clean to the Goodix worker.
        // NST2 publishes after CDC has prepared the extended mailbox.
        const uint32_t capability = m->stop_ready;
        const int ready = capability == NX_STOP_MAGIC ? m->swipe_ready == NX_SWIPE_MAGIC :
            capability == NX_STOP_INDEPENDENT && m->magic == NX_EARLY_MAGIC &&
            m->owner == NX_EARLY_OWNER && nx_observer_usb_requested(m->pad) &&
            m->heartbeat && m->heartbeat != NX_WD_TRIP;
        if (!kernel_watchdog || now >= deadline || orderly_token ||
            m->reached[30] || m->reached[31] || !ready || !challenge) {
            emit("\r\nNX769J EDL ERROR ORDERLY UNAVAILABLE\r\n");
            break;
        }
        orderly_token = challenge;
        barrier(NULL);
        m->stop_command = challenge;
        barrier(NULL);
        number("\r\nNX769J EDL STOPPING ", challenge);
        emit("\r\n");
        break;
    }
    default: break;
    }
}

// Keep polling, reporting and enforcing the original watchdog while BSD
// shuts down. GO stays available even if the shutdown worker cannot finish.
static void orderly_poll(volatile struct nx_early_console *m)
{
    if (pending || !orderly_token || m->stop_ack != orderly_token ||
        dwc3_queued(dev) > DWC3_TX_BYTES - 512) return;
    barrier(NULL);
    uint32_t status = m->stop_status;
    if (status & NX_STOP_FAILED) {
        emit("\r\nNX769J EDL ERROR ORDERLY REFUSED\r\n");
        orderly_token = 0;
        return;
    }
    if (!(status & NX_STOP_QUIESCED)) return;
    orderly_tail(m);
    number("\r\nNX769J EDL QUIESCED ", orderly_token);
    number(" ", status);
    emit("\r\nNX769J EDL REQUESTED\r\n");
    pending = 1;
    orderly_token = 0;
}

#ifdef NX769J_DUAL_CDC
static void hot_poll(volatile struct nx_early_console *m, uint64_t now)
{
    static struct nx_hot_stream stream;
    int ready = kernel_watchdog && m->hot_version == NX_HOT_MAGIC && !pending && !orderly_token &&
        !edl.challenge && now < deadline && !m->reached[30] && !m->reached[31];
    uint64_t command = hot_step(&stream, dev, now, counter_hz, ready, ready ? m->hot_ack : 0);
    if (command) {
        barrier(NULL);
        m->hot_command = command;
        barrier(NULL);
    }
}
#endif

static void reset_session(volatile struct nx_early_console *m, unsigned connected)
{
    /* The lease belongs to the boot. Never renew it across a USB reset. */
    pending = 0;
    edl = (struct nx_edl_input){0};
    feed = (struct nx_wd_line){0};
    swipe = (struct nx_swipe_line){0};
    if (connected) publish_swipe(m, nx_swipe_word(0, NX_SWIPE_CANCEL, counter_ticks()));
    uint8_t discard[64];
    while (dwc3_read(dev, discard, sizeof(discard))) {}
}

void observer(struct nx_diag_handoff *h)
{
    volatile struct nx_early_console *m = (void *)(uintptr_t)h->mailbox;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(counter_hz));
    if (!counter_hz || counter_hz > UINT32_MAX || m->magic != NX_EARLY_MAGIC) return;
    kernel_watchdog = h->kernel_watchdog;
    uint32_t heartbeat = 0;
    deadline = counter_ticks() + NX_WD_BOOT_SECONDS * counter_hz;
    h->stage = 0x100;
    barrier(NULL);
    int live = start_controller();
    h->stage = nx769j_cdc_stage;
    barrier(NULL);
    if (live) {
        h->ready = NX_DIAG_COOKIE;
        barrier(NULL);
    }
    unsigned generation = 0, connected = 0;
    uint64_t overflow = 0, retry = 0, next_wd = 0, next_usb = 0;
    int32_t usb_error=live ? 0:(int32_t)nx769j_cdc_stage;
    for (;;) {
        uint64_t now = counter_ticks();
        if (now>=next_usb) {
            publish_usb(m,now,live,usb_error);
            next_usb=now+counter_hz/20;
        }
        const uint32_t sample = m->heartbeat;
        const unsigned fault = !!m->reached[30] | (!!m->reached[31] << 1);
        if (kernel_watchdog)
            nx_wd_kernel_step(&deadline, &heartbeat, sample, now, counter_hz, fault);
        if (now >= deadline && now >= retry) {
            retry = now + 5 * counter_hz;
            // Send directly from CPU1. The XNU ring can be stalled or full.
            // Bound the last transmit attempt even when the cable disappears.
            if (live && connected && dwc3_ready(dev)) {
                emit("\r\nNX769J WD RESET ");
                emit(!kernel_watchdog ? "host" : fault ? "fault" :
                     sample == NX_WD_TRIP ? "trip" : heartbeat ? "stale" : "boot");
                number(" seen=0x", heartbeat);
                number(" fault=0x", fault);
                number(" peak_dC=0x", (uint32_t)m->peak_dC);
                number(" thermal=0x", m->thermal_flags);
                emit("\r\n");
                const uint64_t stop = counter_ticks() + counter_hz / 200;
                while (dwc3_ready(dev) && dwc3_queued(dev) && counter_ticks() < stop)
                    if (dwc3_poll(dev, 32) < 0) break;
            }
#ifdef NX769J_FAN_AUTO
            fan_before_reset(m);
#endif
            const char *failure = nx_edl_reset(edl_smc_quiet);
            if (live) { emit("\r\nNX769J WD EDL ERROR "); emit(failure); emit("\r\n"); }
        }
        if (!live) { delay_us(NULL, 1000); continue; }
        if (dwc3_poll(dev, 32) < 0) {
            reset_session(m, connected);
            connected = 0;
            live = dwc3_restart(dev) == 0;
            usb_error=live ? 0:-1;
            delay_us(NULL, 1000);
            continue;
        }
        if (!dwc3_ready(dev) || generation != dwc3_rx_generation(dev) || overflow != dwc3_rx_overflow(dev)) {
            generation = dwc3_rx_generation(dev);
            overflow = dwc3_rx_overflow(dev);
            reset_session(m, connected);
            connected = 0;
        } else {
            if (!connected && DWC3_TX_BYTES - dwc3_queued(dev) >= sizeof(h->log) + 128) {
                emit("\r\nNX769J DARWINBOOT 24A446 ExitBootServices OK cpu=1 WD armed boot=45 feed=15\r\n");
                if (kernel_watchdog) emit("NX769J WD owner=XNU\r\n");
                emit(h->log);
                connected = 1;
                seen = 0;
            }
            if (connected && !pending) {
                if (kernel_watchdog && now < deadline && now >= next_wd &&
                    dwc3_queued(dev) <= DWC3_TX_BYTES - 512) {
                    next_wd = now + counter_hz * 2;
                    number("\r\nNX769J WD CPU1 seen=0x", heartbeat);
                    number(" left_ms=0x", (deadline - now) * 1000 / counter_hz);
                    number(" fault=0x", fault);
                    number(" peak_dC=0x", (uint32_t)m->peak_dC);
                    number(" thermal=0x", m->thermal_flags);
                    emit("\r\n");
                }
                uint8_t bytes[64];
                size_t count = dwc3_read(dev, bytes, sizeof(bytes));
                for (size_t i = 0; i < count && !pending; ++i) { ++rx_processed;input(m, bytes[i]); }
                report(m);
                orderly_poll(m);
            } else if (pending && !dwc3_queued(dev)) {
#ifdef NX769J_FAN_AUTO
                fan_before_reset(m);
#endif
                const char *failure = nx_edl_reset(edl_smc);
                emit("\r\nNX769J EDL ERROR "); emit(failure); emit("\r\n");
                pending = 0;
            }
        }
#ifdef NX769J_DUAL_CDC
        /* Give a console EDL request in this poll priority over a profile. */
        hot_poll(m, counter_ticks());
#endif
        delay_us(NULL, 100);
    }
}
