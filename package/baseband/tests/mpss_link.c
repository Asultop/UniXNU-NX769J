// SPDX-License-Identifier: BSD-2-Clause-Patent
// An independent MPSS byte peer. No GLINK, QRTR or QMI calls in the fixture.
#include "Nx769jMpssLink.h"
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>

enum { TxSize = 256, RxSize = 512, Peer = 37u << 16, Ap = 1u << 16 };
static uint32_t words[0x200000 / 4], slave, desc, tx, rx, stores, kicks, revoke_at;
static bool owned, allow_rings, kick_ok;
static struct nx769j_mpss_status status;
#define W(at) words[(at) / 4]
#define TAIL W(desc)
#define HEAD W(desc + 4)
#define RXTAIL W(desc + 8)
#define RXHEAD W(desc + 12)

static int
grant(void *ctx, uint64_t generation, const struct nx769j_mpss_rings *r)
{
    assert(ctx == words);
    if (!owned || generation != 9) return 0;
    return !r || (allow_rings && r->descriptor == desc && r->tx == tx && r->rx == rx &&
        r->tx_size == TxSize && r->rx_size == RxSize);
}

static int
read32(void *ctx, uint32_t at, uint32_t *v)
{
    assert(ctx == words && at < sizeof(words) && !(at & 3));
    *v = W(at);
    return 1;
}

static int
write32(void *ctx, uint32_t at, uint32_t v)
{
    assert(ctx == words && owned && allow_rings && W(slave) == 6 && !(at & 3));
    assert((at >= tx && at < tx + TxSize) || at == desc + 4 || at == desc + 8);
    W(at) = v;
    if (++stores == revoke_at) owned = false;
    return 1;
}

static int
kick(void *ctx, uint32_t client, uint32_t signal)
{
    assert(ctx == words && owned && allow_rings && client == 2 && !signal);
    kicks++;
    return kick_ok;
}

static const struct nx769j_mpss_io io = {words, 9, grant, read32, write32, kick};

static uint32_t
item(uint32_t id, uint32_t size)
{
    uint32_t at = 4096 + W(4108);
    W(at) = id << 16 | 0xa5a5;
    W(at + 4) = (size + 7) & ~7u;
    W(at + 8) = W(at + 4) - size;
    W(4108) += 16 + W(at + 4);
    return at + 16;
}

static void
reset(void)
{
    nx769j_mpss_link_stop();
    memset(words, 0, sizeof(words));
    uint32_t toc = sizeof(words) - 4096;
    W(toc) = 0x434f5424;
    W(toc + 4) = W(toc + 8) = 1;
    W(toc + 32) = 4096;
    W(toc + 36) = W(4104) = W(4112) = 8192;
    W(toc + 44) = W(4100) = 1 << 16;
    W(toc + 48) = 64;
    W(4096) = 0x54525024;
    W(4108) = 32;
    uint32_t input = item(435, 340);
    W(input) = 0x504d5324;
    W(input + 4) = 0x101;
    W(input + 8) = 1;
    W(input + 12) = (1 << 16) | 16;
    memcpy(&W(input + 20), "slave-kernel", 13);
    slave = input + 36;
    desc = item(478, 32);
    tx = item(479, TxSize);
    rx = item(480, RxSize);
    TAIL = HEAD = TxSize - 16;
    RXTAIL = RXHEAD = RxSize - 8;
    stores = kicks = revoke_at = 0;
    owned = allow_rings = kick_ok = true;
}

static void
put(const void *data, uint32_t n)
{
    assert(!(n & 7) && n < RxSize - (RXHEAD + RxSize - RXTAIL) % RxSize);
    for (unsigned i = 0; i < n; ++i) {
        ((uint8_t *)words)[rx + RXHEAD] = ((const uint8_t *)data)[i];
        RXHEAD = (RXHEAD + 1) % RxSize;
    }
}

static void
take(const void *expected, uint32_t n)
{
    assert(!(n & 7) && n <= (HEAD + TxSize - TAIL) % TxSize);
    for (unsigned i = 0; i < n; ++i) {
        assert(((uint8_t *)words)[tx + TAIL] == ((const uint8_t *)expected)[i]);
        TAIL = (TAIL + 1) % TxSize;
    }
}

#define PUT(...) put((uint32_t[]){__VA_ARGS__}, sizeof((uint32_t[]){__VA_ARGS__}))
#define TAKE(...) take((uint32_t[]){__VA_ARGS__}, sizeof((uint32_t[]){__VA_ARGS__}))

static void
poll_ok(uint64_t now)
{
    assert(!nx769j_mpss_link_poll(now, &status));
}

static void
baseline(void)
{
    reset();
    assert(!nx769j_mpss_link_start(&io));
    assert(nx769j_mpss_link_start(&io) == EBUSY);
    poll_ok(0);
    assert(!status.ready && !stores && !kicks);
    W(slave) = 6;
}

static void
open_channel(unsigned reuse)
{
    baseline();
    PUT(Ap, reuse, Peer | 2, 0x10007, 0x52435049, 0x5254, Ap | 4, 0);
    poll_ok(1);
    assert(status.ready && status.channel && !status.dms);
    TAKE(Ap, 1, Ap | 1, reuse, Ap | 2, 7, 0x52435049, 0x5254, Peer | 4, 0);
    TAKE(Ap | 5, 2, 8224, 1, 8224, 2, Ap | 7, 52);
    assert(HEAD == TAIL && RXHEAD == RXTAIL);
    if (reuse) PUT(Peer | 8, 1);
    else PUT(Peer | 5, 2, 52, 19, 64, 21);
    poll_ok(2);
    assert(HEAD == TAIL && !status.transmitted);
    if (reuse) PUT(Peer | 5, 2, 52, 19, 64, 21);
    else PUT(Peer | 8, 1);
    poll_ok(2);
    TAKE(Ap | 9, 19, 52, 0, 1, 2, 1, 0xfffffffeu, 0, 20, 0xffffffffu, 0xfffffffeu,
        2, 0, 0, 0, 0, 0);
    assert(HEAD == TAIL && status.transmitted == 1);
}

static void
server(uint32_t type, uint32_t version)
{
    PUT(Peer | 9, 1, 52, 0, 1, type, 0, 0xfffffffeu, 0, 20, 1, 0xfffffffeu,
        type, 2, version, 0, 0x22, 0);
}

static void
get_mode(void)
{
    open_channel(1);
    server(4, 2);
    poll_ok(3);
    assert(!status.dms);
    TAKE(Ap | 14, 1);
    server(4, 0x123401);
    poll_ok(4);
    assert(status.dms && status.version == 1 && status.instance == 0x1234);
    assert(status.node == 0 && status.port == 0x22 && !status.mode_valid);
    TAKE(Ap | 14, 1, Ap | 9, 21, 40, 0, 1, 1, 1, 0x4000, 0, 7, 0, 0x22,
        0x2d000100, 0);
    assert(HEAD == TAIL);
}

static void
reply(uint32_t id, uint32_t message, uint32_t port, uint32_t flags, bool split)
{
    uint32_t packet[14] = {1, 1, 0, port, flags, 18, 1, 0x4000};
    uint8_t qmi[19] = {2, id, 0, message, 0, 11, 0, 2, 4, 0, 0, 0, 0, 0, 1, 1, 0, 3, 87};
    if (message == 0x26) {
        packet[5] = 19;
        ++qmi[5];
        ++qmi[15];
    }
    memcpy(packet + 8, qmi, sizeof(qmi));
    if (split) {
        PUT(Peer | 9, 2, 13, 39);
        uint32_t start[4] = {0}, end[10] = {0};
        memcpy(start, packet, 13);
        memcpy(end, (uint8_t *)packet + 13, 39);
        put(start, sizeof(start));
        PUT(Peer | 12, 2, 39, 0);
        put(end, sizeof(end));
    } else {
        PUT(Peer | 9, 2, 52, 0);
        put(packet, sizeof(packet));
    }
}

static void
test_transactions(void)
{
    get_mode();
    reply(1, 0x2d, 0x23, 0, false);
    reply(1, 0x26, 0x22, 0, false);
    poll_ok(5);
    assert(!status.mode_valid);
    TAKE(Ap | 14, 2, Ap | 14, 2);
    PUT(Peer | 14, 19, Peer | 14, 21);
    reply(1, 0x2d, 0x22, 1, true);
    poll_ok(6);
    TAKE(Ap | 14, 2);
    TAKE(Ap | 9, 19, 52, 0, 1, 7, 1, 0x4000, 0, 20, 0, 0x22, 7, 1, 0x4000, 0, 0, 0);
    TAKE(Ap | 9, 21, 40, 0, 1, 1, 1, 0x4000, 0, 7, 0, 0x22, 0x26000200, 0);
    assert(status.mode_valid && status.mode == 3 && status.mode_ms == 6 && !status.power_valid);
    reply(2, 0x26, 0x22, 0, false);
    poll_ok(7);
    TAKE(Ap | 14, 2);
    assert(status.replies == 2 && status.power_valid && status.power_ms == 7);
    assert(status.power_flags == 3 && status.battery_level == 87);
    PUT(Peer | 14, 19);
    poll_ok(10007);
    TAKE(Ap | 9, 19, 40, 0, 1, 1, 1, 0x4000, 0, 7, 0, 0x22, 0x2d000300, 0);
    poll_ok(12007);
    assert(status.timeouts == 1);
    TAKE(Ap | 7, 40);
    PUT(Peer | 8, 1, Peer | 5, 1, 64, 55);
    server(5, 0x123401);
    poll_ok(12008);
    TAKE(Ap | 14, 1);
    assert(!status.dms && !status.mode_valid && !status.power_valid && HEAD == TAIL);
    server(4, 1);
    poll_ok(12009);
    assert(status.dms && !status.mode_valid);
    TAKE(Ap | 14, 1, Ap | 9, 55, 40, 0, 1, 1, 1, 0x4000, 0, 7, 0, 0x22, 0x2d000500, 0);
    PUT(Peer | 3, 0);
    assert(nx769j_mpss_link_poll(12010, &status) == ENOTCONN && !status.channel);
    TAKE(Peer | 11, 0, Ap | 3, 0);
    assert(HEAD == TAIL);
}

static void
test_ownership(void)
{
    reset();
    owned = false;
    assert(nx769j_mpss_link_start(&io) == EACCES);
    owned = true;
    W(slave) = 2;
    assert(nx769j_mpss_link_start(&io) == EBUSY);
    W(slave) = 0;
    allow_rings = false;
    assert(nx769j_mpss_link_start(&io) == EACCES);
    allow_rings = true;
    HEAD = 8;
    assert(nx769j_mpss_link_start(&io) == EBUSY && !stores);
    baseline();
    HEAD = 0;
    assert(nx769j_mpss_link_poll(1, &status) == EIO && !stores);
    baseline();
    revoke_at = 1;
    assert(nx769j_mpss_link_poll(1, &status) == EIO && stores == 1 && !kicks && HEAD == TAIL);
    baseline();
    kick_ok = false;
    assert(nx769j_mpss_link_poll(1, &status) == EIO && kicks == 1);
    assert(nx769j_mpss_link_poll(2, &status) == ENOTCONN && kicks == 1);
    baseline();
    poll_ok(1);
    TAIL -= 8;
    assert(nx769j_mpss_link_poll(2, &status) == EIO && kicks == 1);
    baseline();
    poll_ok(1);
    W(slave) |= 8;
    assert(nx769j_mpss_link_poll(2, &status) == ENOTCONN && kicks == 1);
    get_mode();
    unsigned count = stores;
    owned = false;
    assert(nx769j_mpss_link_poll(7, &status) == EACCES && stores == count && !status.dms);
    nx769j_mpss_link_stop();
    assert(stores == count);
}

static void
test_frames(void)
{
    open_channel(0);
    PUT(Peer | 7, 8225, Peer | 7, 640);
    server(4, 1);
    poll_ok(3);
    TAKE(Ap | 8, 0, Ap | 8, 1, Ap | 5, 1, 8224, 3);
    TAKE(Ap | 6, 1, Ap | 5, 1, 8224, 1);
    PUT(Peer | 14, 19);
    assert(nx769j_mpss_link_poll(4, &status) == EINVAL);
    open_channel(1);
    PUT(Peer | 5, 2, 40, 6, 50, 6);
    unsigned before = RXTAIL;
    assert(nx769j_mpss_link_poll(3, &status) == EINVAL && RXTAIL == before);
    open_channel(1);
    PUT(Peer | 9, 1, 8, 16, 1, 4, Peer | 12, 1, 8, 1, 0, 0);
    assert(nx769j_mpss_link_poll(3, &status) == EINVAL);
    open_channel(1);
    PUT(Peer | 9, 1, 8, 0xffffffffu);
    assert(nx769j_mpss_link_poll(3, &status) == EINVAL);
    open_channel(1);
    PUT(Peer | 5, 1);
    before = RXTAIL;
    poll_ok(3);
    assert(RXTAIL == before);
    PUT(32, 999);
    poll_ok(4);
    assert(RXTAIL == RXHEAD);
    open_channel(1);
    for (unsigned i = 0; i < 30; i++) PUT(Peer | 7, 9000);
    poll_ok(3);
    assert((HEAD + TxSize - TAIL) % TxSize == TxSize - 24);
    assert(RXTAIL != RXHEAD);
    for (unsigned i = 0; i < 29; i++) TAKE(Ap | 8, 0);
    poll_ok(4);
    TAKE(Ap | 8, 0);
    assert(RXTAIL == RXHEAD && HEAD == TAIL);
    get_mode();
    PUT(Peer | 9, 1, 52, 0, 1, 1, 0, 0x22, 0, 18, 1, 0x4000);
    put((uint8_t[]){2, 1, 0, 0x2d, 0, 11, 0, 2, 4, 0, 0, 0, 0, 0, 3, 1, 0, 2, 0, 0, 0, 0, 0, 0}, 24);
    poll_ok(5);
    assert(status.rejected == 1 && !status.mode_valid);
}

static void
test_deadlines(void)
{
    get_mode();
    reply(1, 0x2d, 0x22, 0, false);
    poll_ok(5);
    TAKE(Ap | 14, 2, Ap | 7, 40);
    reply(2, 0x26, 0x22, 0, false);
    poll_ok(6);
    assert(!status.power_valid && status.mode_valid && status.rejected == 1);
    assert(nx769j_mpss_link_poll(2005, &status) == ETIMEDOUT && !status.dms);
    get_mode();
    PUT(Peer | 14, 19, Peer | 14, 21);
    reply(1, 0x2d, 0x22, 0, false);
    poll_ok(5);
    reply(2, 0x26, 0x22, 0, false);
    poll_ok(6);
    poll_ok(15005);
    assert(!status.mode_valid && status.power_valid);
    poll_ok(15006);
    assert(!status.mode_valid && !status.power_valid);
    assert(nx769j_mpss_link_poll(15005, &status) == EINVAL);
}

int
main(void)
{
    test_ownership();
    test_transactions();
    test_frames();
    test_deadlines();
    nx769j_mpss_link_stop();
    puts("PASS: MPSS GLINK ownership, IPCRTR and DMS");
    return 0;
}
