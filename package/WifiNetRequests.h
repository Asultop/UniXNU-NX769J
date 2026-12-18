// SPDX-License-Identifier: BSD-2-Clause-Patent
// 24A446 layouts adapted from caihong's WifiNet.cpp and WifiScan*.h.
// Only the 64-bit user ioctl is accepted. Padding never selects kernel copies.
#pragma once
#include "WifiNet.h"
#include <string.h>

namespace nx_wifi::net {
namespace {
constexpr unsigned long setWireless = 0x802869c8, getWireless = 0xc02869c9;
enum RequestType {
    Ssid = 1, Auth = 2, ChannelInfo = 4, Rate = 8, Bssid = 9, Scan = 10, Result = 11,
    Caps = 12, State = 13, Mode = 15, Rssi = 16, Power = 19, Join = 20, JoinResult = 21,
    Leave = 22, Deauth = 29, Multiple = 86, Current = 103
};
enum Association { Pending = 0, Authorized = 1, Failed = 2, Timeout = 9, BadKey = 21 };

struct Request {
    char name[16];
    int32_t type, value;
    uint32_t length, padding;
    uint64_t address;
};
struct JoinRequest {
    uint32_t version;
    uint16_t mode, reserved;
    uint32_t lower, upper, ssidLength;
    uint8_t ssid[32], bssid[6], padding[2];
    uint32_t keyVersion, keyLength, cipher;
    uint16_t flags, index;
    uint8_t key[64], rest[0x290 - 0x8c];
};
struct AssociationEvent {
    uint8_t attempts[10][52];
    uint32_t reserved[2], reason, result, valid;
};
struct LinkEvent {
    uint8_t down, pad[3];
    int32_t rssi;
    uint16_t snr, noise;
    uint8_t reserved[4], involuntary, pad2[3];
    uint32_t reason, subreason, unused;
};
struct Channel { uint32_t version, number, flags; };
struct ScanResult {
    uint32_t version;
    Channel channel;
    uint16_t noiseKnown;
    int16_t noise, snr, rssi;
    uint16_t interval, capability;
    uint8_t bssid[6], rateCount, reserved;
    uint32_t rates[15];
    uint8_t ssidLength, ssid[32], pad[3];
    uint32_t age;
    uint16_t flags, elementLength;
    uint8_t elements[2048], reserved2[68];
    uint64_t timestamp;
    uint8_t tail[16];
};
static_assert(sizeof(Request) == 40 && offsetof(Request, address) == 32);
static_assert(sizeof(JoinRequest) == 656 && offsetof(JoinRequest, key) == 0x4c);
static_assert(sizeof(AssociationEvent) == 540 && offsetof(AssociationEvent, result) == 0x214);
static_assert(sizeof(LinkEvent) == 32);
static_assert(sizeof(ScanResult) == 0x8e8 && offsetof(ScanResult, elements) == 0x8c &&
              offsetof(ScanResult, timestamp) == 0x8d0);

bool zeroAddress(const uint8_t *mac) {
    return !(mac[0] | mac[1] | mac[2] | mac[3] | mac[4] | mac[5]);
}
bool unicast(const uint8_t *mac) {
    return !(mac[0] & 1) && !zeroAddress(mac);
}
// Pinned Ath12kWifi src/nw_wifi.c, nw_board_mac. The shim passes the entire
// line unchanged to lx_platform::log before the station becomes ready.
constexpr char generatedAddress[] =
    "wifi: the firmware and the board give no address: a made-up one is used";
bool validStation(const uint8_t *mac, bool generated) {
    return !generated && unicast(mac);
}
bool authorized(const nw_wifi_status &s) {
    return s.state == NW_STA_UP && s.result == NW_RES_OK && unicast(s.bssid);
}
Association completion(int result, const nw_wifi_status &s) {
    if (result == NW_RES_OK && authorized(s)) return Authorized;
    if (result == NW_RES_BAD_KEY) return BadKey;
    if (result == NW_RES_TIMEOUT) return Timeout;
    return Failed;
}
void wipe(void *data, size_t length) {
    auto *p = static_cast<volatile uint8_t *>(data);
    while (length--) *p++ = 0;
}

int connect(const JoinRequest &r) {
    if (r.version != 1 || !r.ssidLength || r.ssidLength > sizeof(r.ssid) ||
        (!zeroAddress(r.bssid) && !unicast(r.bssid))) return EINVAL;
    const auto *bssid = zeroAddress(r.bssid) ? nullptr : r.bssid;
    if (!r.keyLength) {
        // Never turn a request for protected association into an open join.
        if (r.upper || r.lower > 1 || r.cipher) return EOPNOTSUPP;
        return driverError(nw_wifi_connect(r.ssid, r.ssidLength, bssid, nullptr, 0));
    }
    if (r.cipher == 10 && r.keyLength >= 8 && r.keyLength <= 63)
        return driverError(nw_wifi_connect(r.ssid, r.ssidLength, bssid,
                                           reinterpret_cast<const char *>(r.key), r.keyLength));
    if (r.cipher != 6 || r.keyLength != 32) return EINVAL;
    static constexpr char hex[] = "0123456789abcdef";
    char pmk[64];
    for (unsigned i = 0; i < 32; ++i) {
        pmk[2 * i] = hex[r.key[i] >> 4];
        pmk[2 * i + 1] = hex[r.key[i] & 15];
    }
    const int error = driverError(nw_wifi_connect(r.ssid, r.ssidLength, bssid, pmk, sizeof(pmk)));
    wipe(pmk, sizeof(pmk));
    return error;
}

uint32_t word(const uint8_t *data) {
    uint32_t value;
    memcpy(&value, data, sizeof(value));
    return value;
}

int scan(const uint8_t *data, size_t size, bool multiple) {
    const unsigned type = multiple ? 0x200 : 0x34;
    if (size < type + 4) return EINVAL;
    const unsigned names = multiple ? word(data + 8) : 1;
    if (names > 10) return EINVAL;
    uint32_t length = 0;
    for (unsigned i = 0; i < names; ++i) {
        const unsigned n = word(data + 16 + i * 40);
        if (n > 32) return EINVAL;
        if (names == 1) length = n;
    }
    if (word(data + type) == 3 && nw_wifi_bss_count()) return 0;
    uint32_t mhz[NW_WIFI_SCAN_FREQUENCIES_MAX];
    unsigned used = 0;
    const unsigned start = type + 20;
    const unsigned count = size >= start ? word(data + start - 4) : 0;
    if (count <= 64) {
        if (count && size < start + count * sizeof(Channel)) return EINVAL;
        for (unsigned i = 0; i < count; ++i) {
            const uint8_t *channel = data + start + i * sizeof(Channel);
            const auto n = word(channel + 4), flags = word(channel + 8);
            uint32_t f = 0;
            if ((flags & 8) && n >= 1 && n <= 14) f = n == 14 ? 2484 : 2407 + 5 * n;
            else if ((flags & 16) && n >= 1 && n <= 177) f = 5000 + 5 * n;
            if (!f) continue;
            unsigned j = 0;
            while (j < used && mhz[j] != f) ++j;
            if (j < used) continue;
            if (used == NW_WIFI_SCAN_FREQUENCIES_MAX) { used = 0; break; }
            mhz[used++] = f;
        }
    }
    return driverError(nw_wifi_scan_frequencies(length ? data + 20 : nullptr, length,
                                                used ? mhz : nullptr, used));
}

bool fillChannel(Channel &out, uint32_t mhz) {
    if (mhz == 2484) out = {1, 14, 0xa};
    else if (mhz >= 2412 && mhz <= 2472 && (mhz - 2407) % 5 == 0)
        out = {1, (mhz - 2407) / 5, 0xa};
    else if (mhz >= 5005 && mhz <= 5885 && mhz % 5 == 0)
        out = {1, (mhz - 5000) / 5, 0x12};
    else return false; // no verified 6 GHz Apple80211 flag on this profile
    return true;
}

bool fillResult(ScanResult &out, const nw_bss_info &b, uint32_t capacity, uint64_t now) {
    if (!unicast(b.bssid) || b.ssid_len > sizeof(b.ssid) || b.ie_len > sizeof(b.ie) ||
        !fillChannel(out.channel, b.freq_mhz)) return false;
    out.version = 1;
    out.rssi = b.signal_dbm;
    out.capability = b.caps;
    out.interval = b.beacon_int;
    out.age = b.age_ms;
    const uint64_t age = uint64_t(b.age_ms) * 1000000;
    out.timestamp = now > age ? now - age : 0;
    memcpy(out.bssid, b.bssid, 6);
    out.ssidLength = b.ssid_len;
    memcpy(out.ssid, b.ssid, b.ssid_len);
    const auto offset = offsetof(ScanResult, elements);
    const size_t room = capacity > offset ? capacity - offset : 0;
    out.elementLength = static_cast<uint16_t>(room < b.ie_len ? room : b.ie_len);
    memcpy(out.elements, b.ie, out.elementLength);
    return true;
}
} // namespace
} // namespace nx_wifi::net
