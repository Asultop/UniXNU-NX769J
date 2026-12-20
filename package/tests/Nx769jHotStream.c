/* SPDX-License-Identifier: MIT
 * Exercise the observer parser and Dwc3.c with a simulated controller.
 * The host owns the simulated MMIO registers and retires real DMA slots. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "Dwc3Regs.h"
#include "Nx769jHotStream.h"

enum { HotOut = 8, HotIn = 9, Hz = 1000 };
static uint32_t regs[0x10000 / 4];
static _Alignas(DWC3_DMA_ALIGNMENT) uint8_t arena[DWC3_DMA_BYTES];
static _Alignas(DWC3_CONTEXT_ALIGNMENT) uint8_t context[DWC3_CONTEXT_BYTES];
static struct dwc3 *const dev = (void *)context;
static struct nx_hot_stream stream;
static unsigned event_pos, commands, sequence, packet_size = 512;
static uint64_t now, command, ack;
static int ready = 1;
static uint8_t request[HotLimit + 64], response[HotLimit + 64], pattern[HotLimit];

static uint32_t read_reg(void *cookie, uint32_t reg)
{
    (void)cookie;
    return regs[reg / 4];
}

static void write_reg(void *cookie, uint32_t reg, uint32_t value)
{
    (void)cookie;
    if (reg == DWC3_DCTL) value &= ~DWC3_DCTL_CSFTRST;
    for (unsigned ep = 0; ep < 10; ++ep)
        if (reg == DWC3_DEPCMD(ep)) value &= ~DWC3_DEPCMD_CMDACT;
    if (reg == DWC3_GEVNTCOUNT(0)) regs[reg / 4] -= value;
    else regs[reg / 4] = value;
}

static void barrier(void *cookie) { (void)cookie; }
static void delay(void *cookie, uint32_t us) { (void)cookie; (void)us; }
static void sync_dma(void *cookie, void *p, size_t n, enum dwc3_sync_direction dir)
{
    (void)cookie; (void)p; (void)n; (void)dir;
}

static void event(uint32_t word)
{
    memcpy(arena + event_pos, &word, sizeof(word));
    event_pos = (event_pos + sizeof(word)) % 4096;
    regs[DWC3_GEVNTCOUNT(0) / 4] = sizeof(word);
    assert(dwc3_poll(dev, 1) == 1);
}

static struct dwc3_trb *trb(unsigned ep)
{
    return (void *)(arena + 4096 + ep * 64);
}

static int active(unsigned ep)
{
    struct dwc3_snapshot state;
    dwc3_snapshot(dev, &state);
    return !!(state.active_endpoints & (1u << ep));
}

static void complete(unsigned ep, unsigned residual)
{
    assert(active(ep));
    trb(ep)->size = residual;
    event((ep << 1) | (DWC3_DEPEVT_XFERCOMPLETE << 6));
}

static void setup(unsigned index, unsigned value)
{
    uint8_t packet[8] = {0x21, 0x22, (uint8_t)value, 0, (uint8_t)index, 0, 0, 0};
    if (index == 255) {
        packet[0] = packet[4] = 0;
        packet[1] = 9; /* SET_CONFIGURATION */
    }
    memcpy(arena + 8192, packet, sizeof(packet));
    complete(0, 0);
    event(2u | (DWC3_DEPEVT_XFERNOTREADY << 6) | (DEPEVT_STATUS_CONTROL_STATUS << 12));
    complete(1, 0);
}

static void attach(void)
{
    event((DWC3_DEVT_USBRST << 8) | 1);
    event((DWC3_DEVT_CONNECTDONE << 8) | 1);
    setup(255, 1);
    setup(0, 1);
    setup(2, 1);
    assert(dwc3_ready(dev));
}

static void tick(void)
{
    assert(!dwc3_poll(dev, 32));
    uint64_t value = hot_step(&stream, dev, ++now, Hz, ready, ready ? ack : 0);
    if (value) {
        ++commands;
        command = value;
    }
}

static void wait_slot(unsigned ep)
{
    for (unsigned i = 0; !active(ep) && i < 512; ++i) tick();
    assert(active(ep));
}

static void send_bytes(const void *src, unsigned count, unsigned fragment)
{
    const uint8_t *p = src;
    while (count) {
        unsigned n = count < fragment ? count : fragment;
        wait_slot(HotOut);
        assert(n && n <= HotBlock && trb(HotOut)->size == HotBlock);
        memcpy(arena + 8192 + 2 * HotBlock, p, n);
        complete(HotOut, HotBlock - n);
        tick();
        count -= n;
        p += n;
    }
}

/* Use a bitwise oracle independent of the observer's streaming table. */
static uint32_t crc32(const void *data, unsigned n)
{
    const uint8_t *p = data;
    uint32_t crc = UINT32_MAX;
    while (n--) {
        crc ^= *p++;
        for (unsigned i = 0; i < 8; ++i)
            crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1)));
    }
    return ~crc;
}

static unsigned frame(uint8_t *wire, unsigned op, const void *body, unsigned n)
{
    uint32_t hdr[] = {0x31544f48, op, ++sequence, n, crc32(body, n)};
    memcpy(wire, hdr, 20);
    if (n) memcpy(wire + 20, body, n);
    return n + 20;
}

static void expect(unsigned seq, unsigned status, const void *body, unsigned n)
{
    unsigned offset = 0;
    while (offset < 20 + n) {
        wait_slot(HotIn);
        unsigned bytes = trb(HotIn)->size;
        assert(bytes && bytes <= HotBlock && bytes <= 20 + n - offset);
        memcpy(response + offset, arena + 8192 + 3 * HotBlock, bytes);
        offset += bytes;
        complete(HotIn, 0);
    }
    if ((20 + n) % packet_size == 0) {
        assert(active(HotIn) && !trb(HotIn)->size && dwc3_hot_pending(dev));
        assert(!dwc3_hot_reply(dev, "x", 1));
        complete(HotIn, 0);
    }
    assert(!active(HotIn) && !dwc3_hot_pending(dev));
    uint32_t hdr[] = {0x52544f48, status, seq, n, crc32(body, n)};
    assert(!memcmp(response, hdr, 20));
    assert(!n || !memcmp(response + 20, body, n));
}

static void exchange(unsigned op, const void *body, unsigned n,
                     unsigned status, const void *result, unsigned size)
{
    unsigned bytes = frame(request, op, body, n);
    if (!(bytes % 64)) request[bytes++] = 0;
    send_bytes(request, bytes, HotBlock);
    expect(sequence, status, result, size);
}

static void console(void)
{
    const char log[] = "console";
    assert(dwc3_ready(dev) && dwc3_queue(dev, log, sizeof(log)) == sizeof(log));
    assert(!dwc3_poll(dev, 32) && !memcmp(arena + 8192 + 5 * HotBlock, log, sizeof(log)));
    complete(5, 0);
    assert(!dwc3_queued(dev));
    uint8_t rx[3];
    memcpy(arena + 8192 + 4 * HotBlock, "in\n", 3);
    complete(4, HotBlock - 3);
    assert(dwc3_read(dev, rx, 3) == 3 && !memcmp(rx, "in\n", 3));
}

static void control_tests(void)
{
    const uint32_t caps[] = {0x76900002, 1, 524288, 4096};
    const uint32_t idle[] = {0x76900001, 1, 0, 0};
    const uint32_t value = 3;
    exchange(0x7692, NULL, 0, 0, caps, 16);
    for (unsigned split = 1; split < 24; ++split) {
        unsigned n = frame(request, NX_HOT_SET, &value, 4);
        send_bytes(request, split, 1);
        assert(commands == split - 1);
        send_bytes(request + split, n - split, HotBlock);
        expect(sequence, 0, idle, 16);
        assert(command == ((uint64_t)sequence << 32 | value) && commands == split);
    }
    unsigned n = frame(request, NX_HOT_SET, &value, 4);
    request[16] ^= 1;
    send_bytes(request, n, 1);
    expect(sequence, 22, idle, 16);
    assert(commands == 23);
    ack = command;
    uint32_t applied[] = {0x76900001, 1, (uint32_t)(ack >> 32), value};
    exchange(NX_HOT_STATUS, NULL, 0, 0, applied, 16);
    for (unsigned pad = 0; pad < 2; ++pad) {
        uint32_t count = 492;
        n = frame(request, 11, pattern, count);
        if (pad) request[n++] = 0;
        n += frame(request + n, NX_HOT_PING, NULL, 0);
        send_bytes(request, n, HotBlock);
        expect(sequence - 1, 0, &count, 4);
        expect(sequence, 0, applied, 16);
    }
}

static void benchmark_tests(void)
{
    const uint32_t sizes[] = {1, 44, 108, 256, 491, 492, 493, 512, 4075, 4076, 4077,
                              4095, 4096, 4097, 8172, 8192, 262144, 524288};
    for (unsigned i = 0; i < sizeof(sizes) / sizeof(*sizes); ++i) {
        uint32_t n = sizes[i];
        exchange(11, pattern, n, 0, &n, 4);
        exchange(12, &n, 4, 0, pattern, n);
        assert(sizeof(stream) < 4608);
    }
    uint32_t n = 0;
    exchange(11, NULL, 0, 22, NULL, 0);
    exchange(12, &n, 4, 22, NULL, 0);
    n = HotLimit + 1;
    exchange(12, &n, 4, 22, NULL, 0);
    pattern[4096] ^= 1;
    exchange(11, pattern, 4097, 22, NULL, 0); /* Valid CRC, wrong pattern. */
    pattern[4096] ^= 1;
    n = frame(request, 11, pattern, 8193);
    request[n - 1] ^= 1;
    send_bytes(request, n, 137);
    expect(sequence, 22, NULL, 0);

    /* Split one IN completion. Subsequent bytes must come from its suffix. */
    n = 8172;
    send_bytes(request, frame(request, 12, &n, 4), 7);
    wait_slot(HotIn);
    assert(trb(HotIn)->size == HotBlock);
    uint8_t *in = arena + 8192 + 3 * HotBlock;
    memcpy(response, in, HotBlock);
    complete(HotIn, HotBlock);
    assert(!memcmp(in, response, HotBlock));
    complete(HotIn, HotBlock - 533);
    assert(trb(HotIn)->size == HotBlock - 533 && !memcmp(in, response + 533, HotBlock - 533));
    complete(HotIn, 0);
    console();
    wait_slot(HotIn);
    assert(trb(HotIn)->size == HotBlock && !memcmp(in, pattern + HotBlock - 20, HotBlock));
    complete(HotIn, 0);
    assert(active(HotIn) && !trb(HotIn)->size);
    complete(HotIn, 0);
    /* The final suffix can itself be an exact packet multiple after a retry. */
    assert(dwc3_hot_reply(dev, pattern, 600));
    wait_slot(HotIn);
    complete(HotIn, 512);
    assert(trb(HotIn)->size == 512 && !memcmp(in, pattern + 88, 512));
    complete(HotIn, 0);
    assert(active(HotIn) && !trb(HotIn)->size);
    complete(HotIn, 0);
}

static uint8_t begin[] = "\0\0\0\0\4\0\0\0\0\0\0\0nx769j/ui.profile";
static uint8_t get[] = "\0\0\0\0\0\0\0\0\4\0\0\0nx769j/ui.profile";
static uint32_t profile = 4;

static void stage(void)
{
    uint32_t received = 4;
    exchange(2, begin, sizeof(begin), 0, NULL, 0);
    exchange(3, &profile, 4, 0, &received, 4);
}

static void profile_tests(void)
{
    unsigned saved = commands;
    uint32_t crc = crc32(&profile, 4), bad = crc ^ 1u;
    uint32_t previous[] = {4, 0, (uint32_t)ack};
    uint32_t updated[] = {4, 0, profile};
    for (unsigned i = 0; i < sizeof(begin); ++i) {
        begin[i] ^= 1;
        exchange(2, begin, sizeof(begin), 22, NULL, 0);
        begin[i] ^= 1;
    }
    exchange(2, begin, sizeof(begin) - 1, 22, NULL, 0);
    get[12] ^= 1;
    exchange(5, get, sizeof(get), 22, NULL, 0);
    get[12] ^= 1;
    exchange(3, &profile, 4, 22, NULL, 0);
    stage();
    exchange(3, &profile, 1, 22, NULL, 0);
    exchange(4, &crc, 4, 22, NULL, 0);
    stage();
    exchange(4, &bad, 4, 22, NULL, 0);
    exchange(4, &crc, 4, 22, NULL, 0);
    stage();
    exchange(5, get, sizeof(get), 0, previous, sizeof(previous));
    exchange(4, &crc, 4, 22, NULL, 0);
    stage();
    unsigned n = frame(request, 4, &crc, 4);
    request[16] ^= 1;
    send_bytes(request, n, 1);
    expect(sequence, 22, NULL, 0);
    exchange(4, &crc, 4, 22, NULL, 0);
    stage();
    n = frame(request, 4, &crc, 4);
    uint32_t stale = (uint32_t)(ack >> 32);
    memcpy(request + 8, &stale, 4);
    send_bytes(request, n, HotBlock);
    expect(stale, 22, NULL, 0);
    profile = 5;
    stage();
    bad = crc32(&profile, 4);
    exchange(4, &bad, 4, 22, NULL, 0);
    profile = 4;
    assert(commands == saved);

    exchange(2, begin, sizeof(begin), 0, NULL, 0);
    for (uint32_t i = 1; i <= 4; ++i)
        exchange(3, (uint8_t *)&profile + i - 1, 1, 0, &i, 4);
    exchange(4, &crc, 4, 0, NULL, 0);
    assert(commands == saved + 1 && command == ((uint64_t)sequence << 32 | profile));
    exchange(5, get, sizeof(get), 0, previous, sizeof(previous));
    ack = command;
    exchange(5, get, sizeof(get), 0, updated, sizeof(updated));
    exchange(4, &crc, 4, 22, NULL, 0);
    assert(commands == saved + 1);
}

static void reset_tests(void)
{
    unsigned saved = commands;
    uint32_t crc = crc32(&profile, 4);
    for (unsigned i = 0; i < 5; ++i) {
        stage();
        if (i == 0) now += 3 * Hz;
        if (i == 1) { ready = 0; tick(); ready = 1; }
        if (i == 2) { setup(2, 0); setup(2, 1); }
        if (i == 3) attach();
        if (i == 4) { event((DWC3_DEVT_DISCONN << 8) | 1); attach(); }
        exchange(4, &crc, 4, 22, NULL, 0);
    }
    for (unsigned i = 0; i < 6; ++i) {
        stage();
        uint32_t gen = dwc3_rx_generation(dev), session = dwc3_hot_session(dev);
        frame(request, 4, &crc, 4);
        if (i == 0 || i == 1) {
            send_bytes(request, i ? 22 : 9, HotBlock);
            now += 3 * Hz;
            tick();
        } else if (i == 2 || i == 3) {
            request[i == 2 ? 0 : 15] ^= 0xff;
            send_bytes(request, 20, HotBlock);
        } else {
            uint32_t n = 8192;
            send_bytes(request, frame(request, 12, &n, 4), HotBlock);
            wait_slot(HotIn);
            console();
            if (i == 4) setup(2, 0);
            else { now += 3 * Hz; tick(); }
        }
        assert(dwc3_hot_session(dev) != session && !active(HotIn) && !active(HotOut));
        assert(!dwc3_hot_pending(dev) && dwc3_rx_generation(dev) == gen);
        console();
        setup(2, 1);
        exchange(4, &crc, 4, 22, NULL, 0);
    }
    assert(commands == saved);
}

int main(void)
{
    const struct dwc3_platform io = {NULL, read_reg, write_reg, delay, sync_dma, barrier, NULL};
    const struct dwc3_identity id = {0x1209, 0x316e, "UniXNU", "CDC", "NX769J24A446"};
    regs[DWC3_GSNPSID / 4] = 0x33310000;
    regs[DWC3_GHWPARAMS1 / 4] = 1u << 15;
    regs[DWC3_GHWPARAMS3 / 4] = (10u << 12) | (5u << 18);
    regs[DWC3_DSTS / 4] = DWC3_DSTS_DEVCTRLHLT;
    assert(!dwc3_init(dev, sizeof(context), &io, &id, arena, 0x90000000, sizeof(arena)));
    assert(!dwc3_start(dev));
    for (unsigned i = 0; i < HotLimit; ++i) pattern[i] = (uint8_t)i;
    attach();
    control_tests();
    benchmark_tests();
    profile_tests();
    reset_tests();
    regs[DWC3_DSTS / 4] |= DWC3_DSTS_FULLSPEED1;
    packet_size = 64;
    attach();
    for (uint32_t n = 44; n <= 492; n += 64) {
        exchange(11, pattern, n, 0, &n, 4);
        exchange(12, &n, 4, 0, pattern, n);
    }
    printf("HOT1 simulated DMA passed: %u requests, %u mailbox writes, %zu bytes of parser state\n",
           sequence, commands, sizeof(stream));
    return 0;
}
