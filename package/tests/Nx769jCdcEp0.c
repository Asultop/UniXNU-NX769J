/* Exercise EP0 SETUP ownership at attach, bus reset and reconnect. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "Dwc3.h"
#include "Dwc3Regs.h"
#ifdef NX769J_DUAL_CDC
#include "Nx769jHot.h"
#endif

static uint32_t regs[0x10000 / 4];
static _Alignas(DWC3_DMA_ALIGNMENT) uint8_t arena[DWC3_DMA_BYTES];
static _Alignas(DWC3_CONTEXT_ALIGNMENT) uint8_t context[DWC3_CONTEXT_BYTES];
static unsigned ep0_starts, starts_at_attach, event_offset;

static uint32_t read_reg(void *cookie, uint32_t offset)
{
    (void)cookie;
    return regs[offset / 4];
}

static void write_reg(void *cookie, uint32_t offset, uint32_t value)
{
    (void)cookie;
    if (offset == DWC3_DCTL) {
        if (value & DWC3_DCTL_RUN_STOP) starts_at_attach = ep0_starts;
        value &= ~DWC3_DCTL_CSFTRST;
    }
    for (unsigned ep = 0; ep < 10; ++ep) {
        if (offset != DWC3_DEPCMD(ep)) continue;
        if (ep == 0 && (value & 15u) == DWC3_DEPCMD_STARTTRANSFER) ++ep0_starts;
        value &= ~DWC3_DEPCMD_CMDACT;
    }
    if (offset == DWC3_GEVNTCOUNT(0)) regs[offset / 4] -= value;
    else regs[offset / 4] = value;
}

static void barrier(void *cookie) { (void)cookie; }
static void delay(void *cookie, uint32_t us) { (void)cookie; (void)us; }
static void sync_dma(void *cookie, void *buffer, size_t size, enum dwc3_sync_direction direction)
{
    (void)cookie; (void)buffer; (void)size; (void)direction;
}

static void event(struct dwc3 *dev, uint32_t word)
{
    memcpy(arena + event_offset, &word, sizeof(word));
    event_offset += sizeof(word);
    regs[DWC3_GEVNTCOUNT(0) / 4] = sizeof(word);
    assert(dwc3_poll(dev, 1) == 1);
}

static void device_event(struct dwc3 *dev, unsigned type) { event(dev, (type << 8) | 1); }

/* Mirror the transport's DMA layout; the synthetic controller retires TRBs. */
static void complete(struct dwc3 *dev, unsigned ep, unsigned residual)
{
    struct dwc3_trb *t = (void *)(arena + 4096 + ep * 64);
    t->size = residual;
    event(dev, (ep << 1) | (DWC3_DEPEVT_XFERCOMPLETE << 6));
}
static void control(struct dwc3 *dev, uint8_t type, uint8_t request, uint8_t value)
{
    const uint8_t setup[8] = {type, request, value, 0, 0, 0, 0, 0};
    memcpy(arena + 8192, setup, sizeof(setup));
    complete(dev, 0, 0);
    event(dev, 2u | (DWC3_DEPEVT_XFERNOTREADY << 6) | (DEPEVT_STATUS_CONTROL_STATUS << 12));
    complete(dev, 1, 0);
}

#ifdef NX769J_DUAL_CDC
static void hot_dtr(struct dwc3 *dev, int on)
{
    const uint8_t request[8] = {0x21, 0x22, (uint8_t)on, 0, 2, 0, 0, 0};
    memcpy(arena + 8192, request, sizeof(request));
    complete(dev, 0, 0);
    event(dev, 2u | (DWC3_DEPEVT_XFERNOTREADY << 6) | (DEPEVT_STATUS_CONTROL_STATUS << 12));
    complete(dev, 1, 0);
}
static void hot_test(struct dwc3 *dev)
{
    size_t n;
    for (int fs = 0; fs < 2; ++fs) {
        const uint8_t *cfg = dwc3_descriptor(dev, 2, 0, fs, &n);
        assert(n == 141 && cfg[2] == n && cfg[4] == 4);
        unsigned endpoints = 0, iads = 0;
        for (unsigned pos = 0; pos < n; pos += cfg[pos]) {
            assert(cfg[pos] >= 2 && pos + cfg[pos] <= n);
            if (cfg[pos+1] == 11) assert(cfg[pos+2] == 2*iads++);
            if (cfg[pos+1] == 5) {
                unsigned addr = cfg[pos+2];
                endpoints |= 1u << ((addr & 15)*2 + (addr >> 7));
                if (cfg[pos+3] == 2) assert(cfg[pos+4] + 256*cfg[pos+5] == (fs ? 64 : 512));
            }
        }
        assert(iads == 2 && endpoints == 0x3b8);
    }
    unsigned gen = dwc3_rx_generation(dev);
    hot_dtr(dev, 1);
    unsigned session = dwc3_hot_session(dev);
    struct nx_hot_packet pkt = {0x31544f48, NX_HOT_SET, 25, 4, 0, 3};
    pkt.crc = nx_hot_crc(&pkt.value, 4);
    assert(nx_hot_crc("123456789", 9) == 0xcbf43926);
    struct nx_hot_reader reader = {0};
    struct nx_hot_reply reply;
    uint8_t *rx = arena + 8192 + 2 * 4096;
    for (unsigned i = 0; i < sizeof(pkt); ++i) {
        *rx = ((const uint8_t *)&pkt)[i];
        complete(dev, 8, 4095);
        assert(dwc3_hot_read(dev, (uint8_t *)&reader.packet + reader.used, nx_hot_need(&reader)) == 1);
        assert(nx_hot_complete(&reader, 1) == (i == sizeof(pkt)-1));
        assert(dwc3_poll(dev, 1) == 0);
    }
    assert(!memcmp(&pkt, &reader.packet, sizeof(pkt)));
    assert(!nx_hot_handle(&pkt, &reply, 0, 0) && reply.status == 16);
    assert(nx_hot_handle(&pkt, &reply, 1, 0) == ((uint64_t)25 << 32 | 3));
    assert(!reply.status && reply.seq == 25 && reply.magic == 0x52544f48);
    assert(dwc3_hot_reply(dev, &reply, sizeof(reply)));
    assert(!dwc3_hot_reply(dev, &reply, sizeof(reply)));
    assert(!dwc3_poll(dev, 1) && !memcmp(arena + 8192 + 3 * 4096, &reply, sizeof(reply)));
    complete(dev, 9, 0);
    pkt.crc ^= 1;
    assert(!nx_hot_handle(&pkt, &reply, 1, 0) && reply.status == 22);
    pkt.len = UINT32_MAX;
    assert(!nx_hot_handle(&pkt, &reply, 1, 0) && reply.status == 22);
    pkt.len = pkt.crc = 0;
    pkt.op = 10;
    assert(!nx_hot_handle(&pkt, &reply, 1, 0) && reply.status == 45);
    pkt.op = NX_HOT_PING;
    assert(!nx_hot_handle(&pkt, &reply, 1, 0) && !reply.status);
    memcpy(rx, &pkt, sizeof(pkt));
    complete(dev, 8, 4096 - sizeof(pkt));
    hot_dtr(dev, 0);
    assert(dwc3_hot_session(dev) != session && dwc3_rx_generation(dev) == gen);
    assert(!dwc3_hot_read(dev, &reader, sizeof(reader)) && dwc3_ready(dev));
    puts("Dual ACM descriptors, isolated DTR, HOT1 fragmentation, CRC and bounds passed");
}
#endif

static void session_test(struct dwc3 *dev)
{
    const char shot[] = "visible pixels";
    const uint8_t *bulk = arena + 8192 + 5 * 4096;
    assert(!dwc3_session_offer(dev, shot, sizeof(shot)));
    control(dev, 0, 9, 1);
    control(dev, 0x21, 0x22, 1);
    assert(dwc3_ready(dev));
    assert(!dwc3_session_offer(dev, shot, 4097));
    assert(dwc3_queue(dev, "log", 3) == 3);
    assert(dwc3_session_offer(dev, shot, sizeof(shot)));
    assert(!dwc3_session_offer(dev, shot, sizeof(shot)));
    assert(dwc3_poll(dev, 1) == 0 && !memcmp(bulk, shot, sizeof(shot)));
    complete(dev, 5, 4);
    assert(dwc3_tx_completed(dev) == sizeof(shot) - 4);
    assert(dwc3_session_pending(dev) && !memcmp(bulk, shot + sizeof(shot) - 4, 4));
    complete(dev, 5, 0);
    assert(!dwc3_session_pending(dev) && dwc3_queued(dev) == 3 && !memcmp(bulk, "log", 3));
    complete(dev, 5, 0);
    assert(dwc3_queued(dev) == 0);
    assert(dwc3_tx_completed(dev) == sizeof(shot) + 3);
    assert(dwc3_session_offer(dev, shot, sizeof(shot)) && dwc3_poll(dev, 1) == 0);
    control(dev, 0x21, 0x22, 0);
    assert(!dwc3_session_pending(dev) && !dwc3_ready(dev));
    control(dev, 0x21, 0x22, 1);
    assert(!dwc3_session_pending(dev) && !dwc3_queued(dev));
    assert(dwc3_session_offer(dev, shot, sizeof(shot)) && dwc3_poll(dev, 1) == 0);
    device_event(dev, DWC3_DEVT_USBRST);
    assert(!dwc3_session_pending(dev) && !dwc3_ready(dev));
}

static void restart_test(struct dwc3 *dev)
{
    struct dwc3_snapshot state;
    uint8_t bytes[4096];
    uint8_t *out = arena + 8192 + 4 * 4096;
    control(dev, 0, 9, 1);
    control(dev, 0x21, 0x22, 1);
    for (unsigned i = 0; i < sizeof(bytes); i++) out[i] = (uint8_t)i;
    complete(dev, 4, 0);
    assert(dwc3_rx_pending(dev) == sizeof(bytes) && !dwc3_rx_overflow(dev));
    dwc3_snapshot(dev, &state);
    assert(!(state.active_endpoints & (1u << 4)));
    assert(dwc3_read(dev, bytes, sizeof(bytes)) == sizeof(bytes));
    assert(!memcmp(bytes, out, sizeof(bytes)) && dwc3_poll(dev, 1) == 0);
    dwc3_snapshot(dev, &state);
    assert(state.active_endpoints & (1u << 4));
    assert(dwc3_queue(dev, "kept", 4) == 4);
    assert(dwc3_session_offer(dev, "old", 3));
    assert(!dwc3_poll(dev, 1));
    uint32_t overflow = (DWC3_DEVT_EVNTOVERFLOW << 8) | 1;
    memcpy(arena + event_offset, &overflow, 4);
    regs[DWC3_GEVNTCOUNT(0) / 4] = 4;
    assert(dwc3_poll(dev, 1) == -7);
    regs[DWC3_DSTS / 4] = 0;
    arena[1024] = 0xab;
    assert(dwc3_restart(dev) == -3 && arena[1024] == 0xab);
    regs[DWC3_DSTS / 4] = DWC3_DSTS_DEVCTRLHLT;
    assert(!dwc3_restart(dev) && !arena[1024]);
    event_offset = 0;
    assert(!dwc3_ready(dev) && !dwc3_session_pending(dev) && !dwc3_rx_pending(dev));
    device_event(dev, DWC3_DEVT_USBRST);
    device_event(dev, DWC3_DEVT_CONNECTDONE);
    control(dev, 0, 9, 1);
    control(dev, 0x21, 0x22, 1);
    assert(dwc3_ready(dev) && dwc3_queued(dev) == 4);
    assert(!memcmp(arena + 8192 + 5 * 4096, "kept", 4));
    complete(dev, 5, 0);
    assert(!dwc3_queued(dev));
}

int main(void)
{
    const struct dwc3_platform io = {NULL, read_reg, write_reg, delay, sync_dma, barrier, NULL};
    const struct dwc3_identity id = {0x1209, 0x316d, "UniXNU", "CDC", "NX769J"};
    struct dwc3 *dev = (void *)context;
    regs[DWC3_GSNPSID / 4] = 0x33310000;
    regs[DWC3_GHWPARAMS1 / 4] = 1u << 15;
    regs[DWC3_GHWPARAMS3 / 4] = (6u << 12) | (3u << 18);
#ifdef NX769J_DUAL_CDC
    regs[DWC3_GHWPARAMS3 / 4] = (10u << 12) | (5u << 18);
#endif
    regs[DWC3_DSTS / 4] = DWC3_DSTS_DEVCTRLHLT;
    assert(dwc3_init(dev, sizeof(context), &io, &id, arena, 0x90000000, sizeof(arena)) == 0);
    assert(dwc3_start(dev) == 0);
    assert(starts_at_attach == 1);
    device_event(dev, DWC3_DEVT_USBRST);
    device_event(dev, DWC3_DEVT_CONNECTDONE);
    assert(ep0_starts == 1);
    device_event(dev, DWC3_DEVT_DISCONN);
    device_event(dev, DWC3_DEVT_USBRST);
    device_event(dev, DWC3_DEVT_CONNECTDONE);
    assert(ep0_starts == 2);
    session_test(dev);
    restart_test(dev);
#ifdef NX769J_DUAL_CDC
    hot_test(dev);
#endif
    puts("EP0 attach/reset, session data, partial IN, console, DTR drop and bus reset passed");
    return 0;
}
