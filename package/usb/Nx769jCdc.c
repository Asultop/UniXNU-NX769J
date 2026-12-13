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

/* Single CDC ACM console. Keep its context and event buffers alive through panic. */
static uint8_t context[DWC3_CONTEXT_BYTES] __attribute__((aligned(DWC3_CONTEXT_ALIGNMENT)));
static uint8_t dma[DWC3_DMA_BYTES] __attribute__((aligned(DWC3_DMA_ALIGNMENT)));
_Static_assert(DWC3_DMA_BYTES == QUSB_DOMAIN_DMA_BYTES, "CDC DMA table extent");
static uint8_t tables[QUSB_DOMAIN_PT_BYTES] __attribute__((aligned(QUSB_DOMAIN_PAGE_BYTES)));
static QUSB_DOMAIN_LEASE domain;
static struct dwc3 *const dev = (struct dwc3 *)(void *)context;
static volatile uint8_t *gcc, *usb, *smmu;
static unsigned active, busy, line_size, panic_edl, edl_request;
#ifndef NX769J_CDC_EARLY
static unsigned shot_enabled;
#endif
#ifndef NX769J_CDC_BUILD
#define NX769J_CDC_BUILD "20F66"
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
extern void Nx769jBatteryBoot(void) __attribute__((weak));
#endif
static uint32_t last_setup;
static volatile uint32_t *qscratch;
static uint32_t saved_clock, saved_vbus, init_timeout;
static volatile uint32_t *usb2_refclk;
static uint32_t inherited_refclk, inherited_phy_reset;
static uint64_t counter_hz;
static struct nx_wd watchdog;
static struct nx_wd_line feed_line;
static struct nx_tx_watch tx_watch;
#define GUARD_REARM_TRIES 8
#define GUARD_DROP_LOG_SECONDS 15
static uint32_t cdc_rx_bytes, cdc_stalls, cdc_rearms;
static uint64_t cdc_dropped, cdc_last_drop_log;
/* Last completed check for the panic screen, including failures before enumeration. */
volatile uint32_t nx769j_cdc_stage;
char nx769j_cdc_panic_text[2048];
/* The stage selects the six register labels on the panic panel. */
uint32_t nx769j_cdc_smmu[6];
uint32_t nx769j_cdc_fw;
/* Named executable storage for the optional out-of-tree panic screen.
 * The packer checks its extent and contents before filling it on a copy. */
__asm__(".pushsection __TEXT,__text,regular,pure_instructions\n"
        ".p2align 2\n.globl _nx769j_cdc_screen\n_nx769j_cdc_screen:\n.space 4096\n"
        ".globl _nx769j_cdc_screen_end\n_nx769j_cdc_screen_end:\n.long 0\n.popsection");


static uint32_t read_core(void *cookie, uint32_t offset)
{
    return *(volatile uint32_t *)(usb + offset);
}

static void write_core(void *cookie, uint32_t offset, uint32_t value)
{
    *(volatile uint32_t *)(usb + offset) = value;
    __asm__ volatile("dsb sy" ::: "memory");
}

static int read_resource(void *cookie, QUSB_U64 address, QUSB_U32 *value)
{
    const volatile uint8_t *base;
    if (address & 3) return 0;
    if (address >= QUD_GCC_BASE && address < QUD_GCC_BASE + QUD_GCC_BYTES) {
        base = gcc; address -= QUD_GCC_BASE;
    } else if (address >= QUD_DWC3_BASE && address < QUD_DWC3_BASE + 0x10000) {
        base = usb; address -= QUD_DWC3_BASE;
    } else if (address >= QUD_SMMU_BASE && address < QUD_SMMU_BASE + QUD_SMMU_BYTES) {
        base = smmu; address -= QUD_SMMU_BASE;
    } else return 0;
    if (!base) return 0;
    *value = *(const volatile uint32_t *)(base + address);
    return 1;
}

static void barrier(void *cookie) { __asm__ volatile("dsb sy" ::: "memory"); }
static uint64_t counter_ticks(void)
{
    uint64_t value;
    __asm__ volatile("isb\n\tmrs %0, cntvct_el0" : "=r"(value));
    return value;
}

static void delay_us(void *cookie, uint32_t usec)
{
    uint64_t start = counter_ticks();
    uint64_t ticks = (counter_hz * usec + 999999) / 1000000;
    while (counter_ticks() - start < ticks) {}
}

static void sync_dma(void *cookie, void *ptr, size_t bytes, enum dwc3_sync_direction dir)
{
    uintptr_t start = (uintptr_t)ptr, end = start + bytes;
    if (!bytes || start < (uintptr_t)dma || end < start || end > (uintptr_t)(dma + sizeof(dma))) return;
    for (start &= ~(uintptr_t)(line_size - 1); start < end; start += line_size) {
        if (dir == DWC3_TO_DEVICE) __asm__ volatile("dc cvac, %0" :: "r"(start) : "memory");
        else __asm__ volatile("dc ivac, %0" :: "r"(start) : "memory");
    }
    barrier(NULL);
}

static int read_smmu64(void *cookie, QUSB_U64 address, QUSB_U64 *value)
{
    if (!smmu || (address & 7) || address < QUD_SMMU_BASE ||
        address > QUD_SMMU_BASE + QUD_SMMU_BYTES - 8) return 0;
    *value = *(const volatile QUSB_U64 *)(smmu + (address - QUD_SMMU_BASE));
    return 1;
}

static int write_smmu32(void *cookie, QUSB_U64 address, QUSB_U32 value)
{
    if (!smmu || address < QUD_SMMU_BASE || address > QUD_SMMU_BASE + QUD_SMMU_BYTES - 4 ||
        (address & 3) || !QcomUsbDomainWriteAllowed(&domain, address, value, 4)) return 0;
    *(volatile QUSB_U32 *)(smmu + (address - QUD_SMMU_BASE)) = value;
    return 1;
}

static int write_smmu64(void *cookie, QUSB_U64 address, QUSB_U64 value)
{
    if (!smmu || address < QUD_SMMU_BASE || address > QUD_SMMU_BASE + QUD_SMMU_BYTES - 8 ||
        (address & 7) || !QcomUsbDomainWriteAllowed(&domain, address, value, 8)) return 0;
    *(volatile QUSB_U64 *)(smmu + (address - QUD_SMMU_BASE)) = value;
    return 1;
}

static int clean_tables(void *cookie, void *base, QUSB_U32 bytes)
{
    if (base != tables || bytes != sizeof(tables)) return 0;
    for (size_t i = 0; i < bytes; i += line_size)
        __asm__ volatile("dc cvac, %0" :: "r"(tables + i) : "memory");
    barrier(NULL);
    return 1;
}

static const QUSB_DOMAIN_PLATFORM domain_platform = {
    NULL, read_resource, write_smmu32, read_smmu64, write_smmu64, barrier, delay_us, clean_tables
};

static uint64_t contiguous_pa(uint8_t *buffer, size_t bytes)
{
    uint64_t pa = ml_static_vtop((vm_offset_t)buffer);
    if (!pa || (pa & (QUSB_DOMAIN_PAGE_BYTES - 1))) return 0;
    for (size_t i = QUSB_DOMAIN_PAGE_BYTES; i < bytes; i += QUSB_DOMAIN_PAGE_BYTES) {
        if (ml_static_vtop((vm_offset_t)(buffer + i)) != pa + i) return 0;
    }
    return pa;
}

/* Keep both static allocations pinned even if hardware refuses a rollback. */
static void restore_domain(void)
{
    if (domain.active) (void)QcomUsbDomainRestore(&domain_platform, &domain);
}

/* SM8650 DWC3 wrapper, QSCRATCH at core + 0xf8800. The console only
 * advertises USB2 high speed, so its PIPE clock can use the active UTMI clock. */
enum { ScratchClock = 0x08 / 4, ScratchHs = 0x10 / 4 };
#define PIPE_UTMI_SELECT 1u
#define PIPE_PHYSTATUS_SW (1u << 3)
#define PIPE_UTMI_DISABLE (1u << 8)
#define HS_VBUS_VALID (1u << 20)

static void update_scratch(unsigned reg, uint32_t mask, uint32_t value)
{
    qscratch[reg] = (qscratch[reg] & ~mask) | (value & mask);
    (void)qscratch[reg];
    barrier(NULL);
}

static void switch_pipe_clock(uint32_t selection)
{
    update_scratch(ScratchClock, PIPE_UTMI_DISABLE, PIPE_UTMI_DISABLE);
    delay_us(NULL, 100);
    update_scratch(ScratchClock, PIPE_UTMI_SELECT | PIPE_PHYSTATUS_SW, selection);
    delay_us(NULL, 100);
    update_scratch(ScratchClock, PIPE_UTMI_DISABLE, selection);
}

/* HyperOS4 TCSR base 0x01f40000, Pineapple TCSR_USB2_CLKREF_EN +0xb1118.
 * The branch uses a settling delay rather than a hardware halt indication. */
#define SM8650_USB2_CLKREF 0x01ff1118u
#define CLKREF_ENABLE 1u
#define QUSB2PHY_PRIM_BCR 0x12000u

static int prepare_refclk(void)
{
    nx769j_cdc_stage = 0x506;
    usb2_refclk = (void *)ml_io_map(SM8650_USB2_CLKREF, sizeof(*usb2_refclk));
    if (!usb2_refclk) return 0;
    inherited_refclk = *usb2_refclk;
    if (!(inherited_refclk & CLKREF_ENABLE)) {
        *usb2_refclk = inherited_refclk | CLKREF_ENABLE;
        barrier(NULL);
        delay_us(NULL, 10);
    }
    nx769j_cdc_stage = 0x507;
    nx769j_cdc_smmu[0] = inherited_refclk;
    nx769j_cdc_smmu[1] = *usb2_refclk;
    return (nx769j_cdc_smmu[1] & CLKREF_ENABLE) != 0;
}

/* GCC_QUSB2PHY_PRIM_BCR bit 0 is active high. Preserve a running PHY. */
#define PHY_RESET_ASSERTED 1u
_Static_assert(QUD_OFFSET_OK(QUSB2PHY_PRIM_BCR, QUD_GCC_BYTES), "USB2 reset outside GCC mapping");

static volatile uint32_t *usb2_reset_reg(void)
{
    return (volatile uint32_t *)(gcc + QUSB2PHY_PRIM_BCR);
}

static int release_usb2_reset(void)
{
    volatile uint32_t *reg = usb2_reset_reg();
    inherited_phy_reset = *reg;
    if (inherited_phy_reset & PHY_RESET_ASSERTED) {
        /* msm_eusb2_phy_reset holds reset for 100-150 us with ref_clk on. */
        delay_us(NULL, 100);
        *reg &= ~PHY_RESET_ASSERTED;
        barrier(NULL);
    }
    nx769j_cdc_stage = 0x508;
    nx769j_cdc_smmu[0] = inherited_phy_reset;
    nx769j_cdc_smmu[1] = *reg;
    return !(nx769j_cdc_smmu[1] & PHY_RESET_ASSERTED);
}

static int prepare_usb2(void)
{
    if (!prepare_refclk() || !release_usb2_reset()) return 0;
    nx769j_cdc_stage = 0x505;
    qscratch = (void *)ml_io_map(QUD_DWC3_BASE + 0xf8800, 0x400);
    if (!qscratch) return 0;
    saved_clock = qscratch[ScratchClock];
    saved_vbus = qscratch[ScratchHs];
    uint32_t select = PIPE_UTMI_SELECT | PIPE_PHYSTATUS_SW;
    if ((saved_clock & (select | PIPE_UTMI_DISABLE)) != select) switch_pipe_clock(select);
    update_scratch(ScratchHs, HS_VBUS_VALID, HS_VBUS_VALID);
    return (qscratch[ScratchClock] & (select | PIPE_UTMI_DISABLE)) == select &&
           (qscratch[ScratchHs] & HS_VBUS_VALID);
}

static void restore_usb2(void)
{
    uint32_t dctl = read_core(NULL, DWC3_DCTL);
    if ((dctl & (DWC3_DCTL_RUN_STOP | DWC3_DCTL_CSFTRST)) ||
        !(read_core(NULL, DWC3_DSTS) & DWC3_DSTS_DEVCTRLHLT)) return;
    if (qscratch) {
        update_scratch(ScratchHs, HS_VBUS_VALID, saved_vbus);
        if ((qscratch[ScratchClock] ^ saved_clock) & (PIPE_UTMI_SELECT | PIPE_PHYSTATUS_SW | PIPE_UTMI_DISABLE))
            switch_pipe_clock(saved_clock);
    }
    if (inherited_phy_reset & PHY_RESET_ASSERTED) {
        *usb2_reset_reg() |= PHY_RESET_ASSERTED;
        barrier(NULL);
    }
    if (usb2_refclk && !(inherited_refclk & CLKREF_ENABLE)) {
        *usb2_refclk &= ~CLKREF_ENABLE;
        barrier(NULL);
    }
}

/* One poll owner at a time. Preserve the last host request on the panic screen. */
static void trace_usb(void *cookie, enum dwc3_trace event, uint32_t a, uint32_t b)
{
    if (event == DWC3_TRACE_TIMEOUT && (a == DWC3_DSTS || a == DWC3_DCTL) && qscratch) {
        init_timeout = a == DWC3_DSTS ? 0x6c1 : 0x6c2;
        nx769j_cdc_smmu[0] = inherited_phy_reset;
        nx769j_cdc_smmu[1] = *usb2_reset_reg();
        nx769j_cdc_smmu[2] = *usb2_refclk;
        nx769j_cdc_smmu[3] = b;
        nx769j_cdc_smmu[4] = read_core(NULL, DWC3_GUSB2PHYCFG(0));
        nx769j_cdc_smmu[5] = read_core(NULL, DWC3_GUSB3PIPECTL(0));
    } else if (event == DWC3_TRACE_DEVICE_EVENT)
        nx769j_cdc_stage = 0x800 | (a & 0xff);
    else if (event == DWC3_TRACE_SETUP) {
        last_setup = a;
        nx769j_cdc_stage = 0x900 | ((a >> 16) & 0xff);
    }
    else if (event == DWC3_TRACE_READY && a && b)
        nx769j_cdc_stage = 0xa00;
}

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
#ifndef NX769J_CDC_EARLY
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
#ifndef NX769J_CDC_EARLY
    if (s->phase != SHOT_IDLE) nx769j_shot_release();
#endif
    s->phase = SHOT_IDLE;
    s->rgb = NULL;
}

#ifndef NX769J_CDC_EARLY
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

#ifndef NX769J_CDC_EARLY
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
#ifndef NX769J_CDC_EARLY
                    if (shot_enabled) shot_byte(&shot, bytes[i]);
                    if (keyinject) key_byte(bytes[i]);
#endif
                    if (edl_request) edl_byte(bytes[i]);
                }
#ifndef NX769J_CDC_EARLY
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

/* SMCCC 1.x, including the Qualcomm interrupted-call continuation in x6. */
static struct nx_edl_result edl_smc_call(uint32_t fid, uint64_t arg1, uint64_t arg2, uint64_t arg3, int trace_usb)
{
    /* A timed-out poller can be holding busy in MMIO. The watchdog must
     * never touch the controller, not even to print the reset trace. */
    if (trace_usb) edl_trace_call(fid, arg1);
    register uint64_t x0 __asm__("x0") = fid, x1 __asm__("x1") = arg1;
    register uint64_t x2 __asm__("x2") = arg2, x3 __asm__("x3") = arg3;
    register uint64_t x4 __asm__("x4") = 0, x5 __asm__("x5") = 0;
    register uint64_t x6 __asm__("x6") = 0, x7 __asm__("x7") = 0;
    for (unsigned attempt = 0; attempt < 64; attempt++) {
        __asm__ volatile("dsb sy\n\tsmc #0\n\tisb" : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3),
                         "+r"(x4), "+r"(x5), "+r"(x6), "+r"(x7) ::
                         "x8", "x9", "x10", "x11", "x12", "x13", "x14", "x15", "x16", "x17", "cc", "memory");
        /* Stock ResetRuntimeDxe reissues yielding SCM32 calls with the
         * returned registers while w0 is positive. SCM64 I/O resumes with
         * the original arguments and the continuation in x6. */
        if ((fid >> 24) == 0x02 && (int32_t)x0 > 0) continue;
        if ((fid >> 24) != 0xc2 || x0 != 1) {
            char trace[] = "\r\nNX769J EDL SMC 0000000000000000 0000000000000000\r\n";
            nx_edl_hex(trace + sizeof("\r\nNX769J EDL SMC ") - 1, fid);
            nx_edl_hex(trace + sizeof("\r\nNX769J EDL SMC 0000000000000000 ") - 1, x0);
            if (trace_usb) dwc3_queue(dev, trace, sizeof(trace) - 1);
            return (struct nx_edl_result){(int32_t)x0, x1};
        }
        x1 = arg1;
        x2 = arg2;
        x3 = arg3;
        x4 = x5 = x7 = 0;
    }
    return (struct nx_edl_result){-1, 0};
}

static struct nx_edl_result edl_smc(uint32_t fid, uint64_t a, uint64_t b, uint64_t c)
{
    return edl_smc_call(fid, a, b, c, 1);
}

static struct nx_edl_result edl_smc_quiet(uint32_t fid, uint64_t a, uint64_t b, uint64_t c)
{
    return edl_smc_call(fid, a, b, c, 0);
}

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
#ifndef NX769J_CDC_EARLY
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
#ifndef NX769J_CDC_EARLY
                if (shot_enabled && !input.challenge) shot_byte(&shot, bytes[i]);
#endif
                enum nx_edl_request request = nx_edl_byte(&input, bytes[i]);
                if (request == NX_EDL_PREPARE) {
#ifndef NX769J_CDC_EARLY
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
#ifndef NX769J_CDC_EARLY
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
    const struct dwc3_identity id = {0x1209, 0x316d, "UniXNU", "NX769J XNU console", "NX769J-" NX769J_CDC_BUILD};
    const struct dwc3_platform platform = {NULL, read_core, write_core, delay_us, sync_dma, barrier, trace_usb};
    QUSB_INHERITED state = {0};
    QUSB_SMMU_STATE mapping = {0};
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
#ifndef NX769J_CDC_EARLY
    PE_parse_boot_argn("nx769j-shot", &shot_enabled, sizeof(shot_enabled));
    PE_parse_boot_argn("nx769j-keyinject", &keyinject, sizeof(keyinject));
    if (keyinject != 1 && keyinject != 2) {
        unsigned keys = 0;
        PE_parse_boot_argn("nx769j-keys", &keys, sizeof(keys));
        keyinject = keys == 1 ? 1 : 0;
    } else {
        keyinject = keyinject == 1;
    }
    printf("NX769J CDC key injection %s\n", keyinject ? "on" : "off");
    shot_enabled = shot_enabled == 1;
#endif
    gcc = (void *)ml_io_map(QUD_GCC_BASE, QUD_GCC_BYTES);
    usb = (void *)ml_io_map(QUD_DWC3_BASE, 0x10000);
    QUSB_RESULT status = QcomUsbInspectInherited(read_resource, NULL, &state);
    printf("NX769J CDC clocks=%u cfg=%08x id=%08x role=%u\n", status, state.gcc_cfg_gdscr, state.gsnpsid, (state.gctl >> 12) & 3);
    nx769j_cdc_stage = 0x200 | status;
    if (status == QusbClockOff) {
        unsigned mask = 0;
        for (unsigned i = 0; i < 5; ++i) mask |= (state.gcc_cbcr[i] >> 31) << i;
        nx769j_cdc_stage = 0x220 | mask;
    }
    if (status) return;
    unsigned role = (state.gctl >> 12) & 3;
    nx769j_cdc_stage = 0x310 | (state.gcc_gdscr & 3);
    if (state.gcc_gdscr & 3) return;
    nx769j_cdc_stage = 0x320 | role;
    if (role != 2) return;
    nx769j_cdc_stage = 0x331;
    if (state.dctl & DWC3_DCTL_RUN_STOP) return;
    nx769j_cdc_stage = 0x332;
    if (!(state.dsts & DWC3_DSTS_DEVCTRLHLT)) return;
    smmu = (void *)ml_io_map(QUD_SMMU_BASE, QUD_SMMU_BYTES);
    status = QcomUsbQualifyIdentityDma(read_resource, NULL, &mapping);
    printf("NX769J CDC DMA result=%u mode=%u\n", status, mapping.mode);
    if (status == QusbNoExplicitStream) {
        nx769j_cdc_smmu[0] = mapping.id0;
        nx769j_cdc_smmu[1] = mapping.id1;
        if (!read_resource(NULL, QUD_SMMU_BASE + 0x28, &nx769j_cdc_smmu[2]))
            nx769j_cdc_smmu[2] = UINT32_MAX;
        nx769j_cdc_smmu[3] = mapping.scr0;
        nx769j_cdc_smmu[4] = mapping.valid_count;
        nx769j_cdc_smmu[5] = mapping.stream_count;
    }
    nx769j_cdc_stage = 0x400 | status;
    if (status != QusbQualified && status != QusbNoExplicitStream) return;
    nx769j_cdc_stage = 0x500;
    uint64_t ctr, pa = contiguous_pa(dma, sizeof(dma));
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    nx769j_cdc_stage = 0x501;
    line_size = 4u << ((ctr >> 16) & 15);
    /* The DWC3 transport keeps CPU and DMA ownership on separate 64-byte lines. */
    nx769j_cdc_stage = 0x502;
    if (!pa || line_size > 64) return;
    uint64_t device_address = status == QusbNoExplicitStream ? QUD_DMA_IOVA : pa;
    unsigned bits = read_core(NULL, 0xc140) >> 24;
    nx769j_cdc_stage = 0x504;
    if (bits < 32 || bits > 64 || (bits < 64 && device_address + sizeof(dma) > (1ULL << bits))) return;
    if (status == QusbNoExplicitStream) {
        nx769j_cdc_stage = 0xd01;
        /* The stock DT register window is 1 MiB. Its upper half contains the
         * context banks on this board. Avoid MMIO if IDR1 reports a conflicting layout. */
        if (mapping.id0 != 0x4c017e6b || nx769j_cdc_smmu[2] != 0x5111 ||
            mapping.id1 != 0x60000047) return;
        nx769j_cdc_stage = 0xd02;
        uint64_t table_pa = contiguous_pa(tables, sizeof(tables));
        if (!table_pa) return;
        QUSB_DOMAIN_RESULT result = QcomUsbDomainInstall(&domain_platform, tables, table_pa,
            sizeof(tables), pa, sizeof(dma), &domain);
        if (result != QusbDomainOkay) {
            nx769j_cdc_stage = 0x10000 | (domain.stage << 8) | result;
            nx769j_cdc_smmu[0] = (uint32_t)(domain.last_address - QUD_SMMU_BASE);
            nx769j_cdc_smmu[1] = (uint32_t)domain.last_expected;
            nx769j_cdc_smmu[2] = (uint32_t)domain.last_readback;
            nx769j_cdc_smmu[3] = domain.operation;
            nx769j_cdc_smmu[4] = domain.cb;
            nx769j_cdc_smmu[5] = domain.index;
            restore_domain();
            return;
        }
        device_address = domain.iova;
    }
    nx769j_cdc_stage = 0x505;
    if (!prepare_usb2()) {
        restore_usb2();
        restore_domain();
        return;
    }
    int rc = dwc3_init(context, sizeof(context), &platform, &id, dma, device_address, sizeof(dma));
    if (!rc) rc = dwc3_start(dev);
    printf("NX769J CDC controller start=%d\n", rc);
    nx769j_cdc_stage = init_timeout ? init_timeout : (0x600 | (unsigned)(-rc));
    if (rc) {
        restore_usb2();
        restore_domain();
        return;
    }
    static const char marker[] = "NX769J XNU " NX769J_CDC_BUILD " kernel_bootstrap_thread irqs on\r\n";
    nx769j_cdc_console(marker, sizeof(marker) - 1);
#ifndef NX769J_CDC_EARLY
    /* The gauge's address was identified on this board, so the battery path can arm
     * without a typed command. Weak, because a build without the battery component
     * still has to enumerate. */
    if (Nx769jBatteryBoot != NULL) {
        Nx769jBatteryBoot();
    }
#endif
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
