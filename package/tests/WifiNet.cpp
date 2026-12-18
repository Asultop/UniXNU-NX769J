// SPDX-License-Identifier: BSD-2-Clause-Patent
// Owning mbuf sink and a strict mock of the Ath12kWifi station boundary.
#include <cassert>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include "../WifiNet.h"

namespace {
constexpr int MBUF_DONTWAIT = 1, DLT_EN10MB = 1;
using ifnet_t = int;
struct Packet {
    alignas(4) uint8_t storage[2048];
    uint8_t *frame;
    void *header;
    size_t length;
    Packet *next;
};
using mbuf_t = Packet *;
struct ifnet_stat_increment_param { uint32_t packets_in, bytes_in; };
unsigned live, batches, rx, tx, dropped, refused, tapsIn, tapsOut;
bool failInput, failAlloc, failRcv;
mbuf_t make(size_t size) {
    auto m = new Packet{};
    ++live;
    m->length = size;
    m->frame = m->storage;
    return m;
}
void mbuf_freem(mbuf_t m) {
    assert(live && !m->next);
    --live;
    delete m;
}
void mbuf_freem_list(mbuf_t list) {
    while (list) {
        auto m = list;
        list = list->next;
        m->next = nullptr;
        mbuf_freem(m);
    }
}
auto mbuf_nextpkt(mbuf_t m) { return m->next; }
void mbuf_setnextpkt(mbuf_t m, mbuf_t next) { m->next = next; }
mbuf_t mbuf_next(mbuf_t) { return nullptr; }
void *mbuf_data(mbuf_t m) { return m->frame; }
int mbuf_setdata(mbuf_t m, uint8_t *frame, size_t size) {
    assert(frame == m->storage + 2 && size + 2 <= sizeof(m->storage));
    m->frame = frame;
    m->length = size;
    return 0;
}
int mbuf_allocpacket(int flags, size_t size, unsigned *chunks, mbuf_t *m) {
    assert(flags == MBUF_DONTWAIT && *chunks == 1);
    if (failAlloc) return ENOMEM;
    *m = make(size);
    return 0;
}
int mbuf_pkthdr_setrcvif(mbuf_t, ifnet_t interface) {
    assert(interface == 1);
    return failRcv ? ENXIO : 0;
}
void mbuf_pkthdr_setheader(mbuf_t m, void *p) { m->header = p; }
void mbuf_pkthdr_setlen(mbuf_t m, size_t size) { m->length = size; }
size_t mbuf_pkthdr_len(mbuf_t m) { return m->length; }
void mbuf_adj(mbuf_t m, size_t count) { m->length -= count; m->frame += count; }
int mbuf_copydata(mbuf_t m, size_t offset, size_t size, void *dst) {
    if (offset > m->length || size > m->length - offset) return EINVAL;
    memcpy(dst, m->frame + offset, size);
    return 0;
}
void bpf_tap_in(ifnet_t, int, mbuf_t m, void *, int) {
    assert(!m->header && m->frame[12] == 8 && m->length >= 14);
    ++tapsIn;
}
void bpf_tap_out(ifnet_t, int, mbuf_t m, void *, int) {
    assert(!m->next);
    ++tapsOut;
}
void ifnet_stat_increment_out(ifnet_t, unsigned packets, unsigned bytes, unsigned errors) {
    assert(bytes == packets * 80);
    tx += packets;
    refused += errors;
}
void ifnet_stat_increment_in(ifnet_t, unsigned, unsigned, unsigned errors) { dropped += errors; }
int ifnet_input_extended(ifnet_t, mbuf_t list, mbuf_t tail, ifnet_stat_increment_param *stats) {
    unsigned count = 0, bytes = 0;
    for (auto m = list; m; m = m->next) {
        ++count;
        bytes += static_cast<unsigned>(m->length + 14);
        assert(m->frame == m->storage + 16 && m->header == m->storage + 2);
        assert(m->storage[14] == 8 && m->frame[0] == 0x45);
        if (!m->next) assert(m == tail);
    }
    assert(count == stats->packets_in && bytes == stats->bytes_in);
    mbuf_freem_list(list);
    ++batches;
    if (failInput) return ENXIO;
    rx += count;
    return 0;
}
} // namespace

#include "../WifiNetPackets.h"
#include "../WifiNetRequests.h"

static unsigned joins, scans;
static int cached;
int nw_wifi_connect(const uint8_t *ssid, size_t size, const uint8_t *mac, const char *pass, size_t length) {
    assert(size == 3 && !memcmp(ssid, "abc", 3) && !mac);
    if (joins == 0) assert(!length && !pass);
    if (joins == 1) assert(length == 64 && !memcmp(pass, "ab01", 4));
    if (joins == 2) assert(length == 8 && !memcmp(pass, "12345678", 8));
    ++joins;
    return 0;
}
int nw_wifi_bss_count() { return cached; }
int nw_wifi_scan_frequencies(const uint8_t *ssid, size_t size, const uint32_t *freqs, size_t count) {
    if (!scans) {
        assert(size == 3 && !memcmp(ssid, "abc", 3));
        assert(count == 2 && freqs[0] == 2412 && freqs[1] == 5180);
    } else assert(!size && !ssid && !count && !freqs);
    ++scans;
    return 0;
}

using namespace nx_wifi::net;

void frames() {
    auto *first = make(80);
    auto *bad = first->next = make(13);
    auto *busy = bad->next = make(80);
    busy->next = make(2001);
    first->frame[3] = 17;
    auto queue = [&](mbuf_t m, size_t size, nw_packet_reader read, void (*release)(void *)) {
        assert(size == 80 && !m->next);
        if (m == busy) return driverError(-105);
        uint8_t byte;
        assert(!read(m, 3, &byte, 1) && byte == 17);
        release(m); // Immediate release exposes reads after a successful transfer.
        return 0;
    };
    assert(transmit(1, first, queue) == EMSGSIZE);
    assert(!live && tapsOut == 2 && tx == 1 && refused == 3);
    assert(driverError(-12) == ENOMEM && driverError(-22) == EINVAL &&
           driverError(-100) == ENETDOWN && driverError(-105) == ENOBUFS &&
           driverError(-999) == EIO);
    Receive receive{};
    uint8_t data[2000]{};
    data[12] = 8;
    data[14] = 0x45;
    auto read = [](void *source, size_t offset, void *dst, size_t size) {
        if (!source) return EIO;
        memcpy(dst, static_cast<const uint8_t *>(source) + offset, size);
        return 0;
    };
    for (int i = 0; i < 65; ++i) receive.input(1, data, i == 0 ? 2000 : 60, read);
    assert(rx == 64 && batches == 1 && live == 1 && tapsIn == 65);
    data[14] = 0; // The sink must no longer borrow this buffer.
    failInput = true;
    receive.flush(1);
    assert(!live && dropped == 1 && batches == 2);
    receive.input(1, nullptr, 60, read);
    receive.input(1, data, 13, read);
    receive.input(1, data, 2001, read);
    failAlloc = true;
    receive.input(1, data, 60, read);
    failAlloc = false;
    failRcv = true;
    receive.input(1, data, 60, read);
    assert(!live && dropped == 6);
    failRcv = false;
    receive.input(1, data, 60, read);
    receive.discard();
    assert(!live && batches == 2);
}

void requests() {
    JoinRequest r{};
    r.version = 1;
    r.ssidLength = 3;
    memcpy(r.ssid, "abc", 3);
    assert(!connect(r));
    r.upper = 16;
    assert(connect(r) == EOPNOTSUPP);
    r.cipher = 6;
    r.keyLength = 31;
    assert(connect(r) == EINVAL);
    r.keyLength = 32;
    r.key[0] = 0xab;
    r.key[1] = 1;
    assert(!connect(r));
    r.keyLength = 8;
    r.cipher = 10;
    memcpy(r.key, "12345678", 8);
    assert(!connect(r));
    r.bssid[0] = 1;
    assert(connect(r) == EINVAL && joins == 3);
    wipe(&r, sizeof(r));
    assert(!r.key[0] && !r.keyLength);
    nw_wifi_status s{};
    assert(!unicast(s.mac) && completion(NW_RES_OK, s) == Failed);
    assert(!validStation(s.mac, false));
    s.mac[0] = 1;
    assert(!validStation(s.mac, false));
    s.mac[0] = 2;
    assert(validStation(s.mac, false) && !validStation(s.mac, true));
    s.state = NW_STA_UP;
    assert(!authorized(s));
    s.bssid[0] = 2;
    assert(completion(NW_RES_OK, s) == Authorized);
    assert(completion(NW_RES_TIMEOUT, s) == Timeout && completion(NW_RES_BAD_KEY, s) == BadKey);
    uint32_t data[400]{};
    auto *wire = reinterpret_cast<uint8_t *>(data);
    data[4] = 3;
    memcpy(wire + 20, "abc", 3);
    data[0x44 / 4] = 3;
    Channel channels[] = {{1, 1, 8}, {1, 1, 8}, {1, 36, 16}};
    memcpy(wire + 0x48, channels, sizeof(channels));
    assert(scan(wire, 0x50, false) == EINVAL);
    assert(!scan(wire, sizeof(data), false));
    data[0x34 / 4] = 3;
    cached = 1;
    assert(!scan(wire, sizeof(data), false) && scans == 1);
    data[2] = 11;
    assert(scan(wire, sizeof(data), true) == EINVAL);
    data[2] = 2;
    assert(!scan(wire, sizeof(data), true) && scans == 2);
    nw_bss_info b{};
    ScanResult out{};
    b.bssid[0] = 2;
    b.ie_len = 5;
    b.freq_mhz = 5955;
    assert(!fillResult(out, b, sizeof(out), 0));
    b.freq_mhz = 2412;
    b.signal_dbm = -59;
    b.age_ms = 50;
    assert(fillResult(out, b, 0x8e, 80000000));
    assert(out.channel.number == 1 && out.elementLength == 2 && out.rssi == -59 &&
           !out.noiseKnown && out.timestamp == 30000000);
    b.ie_len = 385;
    assert(!fillResult(out, b, sizeof(out), 0));
}
int main() {
    frames();
    requests();
    puts("PASS: en0 ownership, batches, status and 24A446 Apple80211 wire formats");
}
