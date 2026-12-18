// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J iOS 27.0.1 (24A446). Based on caihong and sheng WifiNet.cpp.
// Ath12kWifi owns the station state, auth, firmware and Linux queues.
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/IOPlatformExpert.h>
#include <sys/kern_event.h>
#include <sys/socket.h>
#include <sys/sockio.h>
#include <sys/proc.h>
#include <sys/systm.h>
#include <net/ethernet.h>
#include <net/if.h>
#include <net/if_dl.h>
#include <net/if_media.h>
#include <net/if_ether.h>
#include <net/if_types.h>
#include <net/kpi_interface.h>
#include <sys/kpi_mbuf.h>
extern "C" {
#include <net/bpf.h>
}
#include "WifiNetPackets.h"
#include "WifiNetRequests.h"
#include "WifiNetRegistry.h"

extern "C" int nx_wifi_post(struct kev_msg *) __asm__("_kev_post_msg_nowait");

namespace nx_wifi::net {
namespace {
// XNU may retain an ifnet after ifnet_detach. Its callbacks keep this gate
// for the boot. Shut it before nw_mainline_shutdown drains accepted packets.
// Never hold it across user copies, ifnet calls or event publication.
IOLock *gate;
ifnet_t active;
void (*signalWorker)();
unsigned cursor;
bool joining, keyed;
Association association;
struct Guard {
    Guard() { IOLockLock(gate); }
    ~Guard() { IOLockUnlock(gate); }
};

// The executor alone writes these fields. Events only capture completions
// during nw_wifi_step. service() notifies the stack after the step returns.
ifnet_t device;
Receive receive;
Registry registry;
bool powered, linked, scanned, changed, completed, lost;
bool generated;
int resultCode, reasonCode;

void event(uint32_t code, void *payload = nullptr, uint32_t length = 0) {
    char name[16] = "en0";
    kev_msg message{};
    message.vendor_code = KEV_VENDOR_APPLE;
    message.kev_class = KEV_IEEE80211_CLASS;
    message.kev_subclass = 1;
    message.event_code = code;
    message.dv[0].data_length = sizeof(name);
    message.dv[0].data_ptr = name;
    message.dv[1].data_length = length;
    message.dv[1].data_ptr = payload;
    if (int error = nx_wifi_post(&message))
        IOLog("NX769J en0 event=%u error=%d\n", code, error);
}

void link(bool up, const nw_wifi_status &s) {
    if (up != linked) {
        linked = up;
        ifnet_set_flags(device, up ? IFF_RUNNING : 0, IFF_RUNNING);
        net_event_data info{};
        info.if_family = IFNET_FAMILY_ETHERNET;
        memcpy(info.if_name, "en", 3);
        kev_msg message{};
        message.vendor_code = KEV_VENDOR_APPLE;
        message.kev_class = KEV_NETWORK_CLASS;
        message.kev_subclass = KEV_DL_SUBCLASS;
        message.event_code = up ? KEV_DL_LINK_ON : KEV_DL_LINK_OFF;
        message.dv[0].data_length = sizeof(info);
        message.dv[0].data_ptr = &info;
        const int error = nx_wifi_post(&message);
        IOLog("NX769J en0 link=%d event-error=%d\n", up, error);
        event(2); // SSID changed
        event(3); // BSSID changed
    } else if (!up || !changed) return;
    LinkEvent payload{};
    payload.down = !up;
    if (up) payload.rssi = s.signal_dbm;
    if (!up && lost) {
        payload.involuntary = 1;
        payload.reason = static_cast<uint32_t>(reasonCode);
    }
    event(4, &payload, sizeof(payload));
}

void input(void *context, size_t length, nw_packet_reader read) {
    if (device && linked && (ifnet_flags(device) & IFF_UP))
        receive.input(device, context, length, read);
}

int output(ifnet_t interface, mbuf_t list) {
    return transmit(interface, list, [interface](mbuf_t m, size_t size, nw_packet_reader read,
                                                 void (*release)(void *)) -> int {
        const auto flags = ifnet_flags(interface);
        if ((flags & (IFF_UP | IFF_RUNNING)) != (IFF_UP | IFF_RUNNING)) return ENETDOWN;
        Guard guard;
        if (active != interface) return ENXIO;
        const int error = driverError(nw_wifi_tx_packet(m, size, read, release));
        if (!error) signalWorker();
        return error;
    });
}

union Buffer {
    uint32_t words[16];
    uint8_t bytes[sizeof(ScanResult)];
    JoinRequest join;
    ScanResult bss;
};

int set(const Request &rq, Buffer &buffer, size_t size) {
    int error = 0;
    switch (rq.type) {
        case Power: {
            if (size < 12 || buffer.words[2] > 1) return EINVAL;
            nw_wifi_status s{};
            nw_wifi_status_get(&s);
            // nw_wifi_power clears association and pending commands even
            // when the caller repeats the currently selected state.
            if ((s.state != NW_STA_OFF) == bool(buffer.words[2])) return 0;
            nw_wifi_power(buffer.words[2]);
            keyed = false;
            break;
        }
        case Leave: case Deauth:
            nw_wifi_disconnect();
            keyed = false;
            break;
        case Scan: case Multiple:
            error = scan(buffer.bytes, size, rq.type == Multiple);
            if (!error) cursor = 0;
            break;
        case Join:
            if (size != sizeof(JoinRequest)) return EINVAL;
            if (joining) return EBUSY;
            error = connect(buffer.join);
            if (!error) {
                keyed = buffer.join.keyLength != 0;
                association = Pending;
                joining = true;
            }
            break;
        default: return EOPNOTSUPP;
    }
    if (!error) signalWorker();
    return error;
}

int get(Request &rq, Buffer &buffer, size_t &length) {
    nw_wifi_status s{};
    nw_wifi_status_get(&s);
    const bool up = authorized(s);
    auto *words = buffer.words;
    auto scalar = [&](uint32_t value) {
        if (!rq.address || !rq.length) {
            rq.value = static_cast<int32_t>(value);
        } else {
            words[0] = 1;
            words[1] = value;
            length = 8;
        }
        return 0;
    };
    switch (rq.type) {
        case State:
            if (up) return scalar(4);
            if (s.state == NW_STA_KEYS || s.state == NW_STA_ASSOC) return scalar(3);
            if (s.state == NW_STA_AUTH) return scalar(2);
            return scalar(s.state == NW_STA_SCANNING ? 1 : 0);
        case Mode: return scalar(1); // station only
        case JoinResult: return scalar(association == Authorized && !up ? Failed : association);
        case Rate: return scalar(up ? s.tx_rate_100kbps / 10 : 0);
        case Power:
            words[0] = words[1] = 1;
            words[2] = s.state != NW_STA_OFF;
            length = 24;
            break;
        case Auth:
            if (!joining && (!up || association != Authorized)) return ENOENT;
            words[0] = words[1] = 1;
            words[2] = keyed ? 0x10 : 0;
            length = 16;
            break;
        case Caps:
            // AES/CCM, WPA2, directed scans and scan completion events.
            buffer.bytes[0] = 0x0c;
            buffer.bytes[1] = 0x40;
            buffer.bytes[2] = buffer.bytes[5] = 0x40;
            length = 12;
            break;
        case Rssi:
            if (!up || s.signal_dbm >= 0) return ENOENT;
            words[0] = words[1] = 1;
            words[3] = words[7] = static_cast<uint32_t>(s.signal_dbm);
            length = 52;
            break;
        case Ssid: case Bssid:
            if (!up || s.ssid_len > sizeof(s.ssid)) return ENOENT;
            length = rq.type == Ssid ? s.ssid_len : sizeof(s.bssid);
            memcpy(buffer.bytes, rq.type == Ssid ? s.ssid : s.bssid, length);
            break;
        case ChannelInfo:
            if (!up || !fillChannel(buffer.bss.channel, s.freq_mhz)) return ENOENT;
            buffer.bss.version = 1;
            length = 16;
            break;
        case Result: case Current: {
            if (rq.type == Current && !up) return ENOENT;
            if (!rq.address || rq.length < offsetof(ScanResult, elements)) return EINVAL;
            uint64_t now;
            absolutetime_to_nanoseconds(mach_continuous_time(), &now);
            const int count = nw_wifi_bss_count();
            for (int index = rq.type == Current ? 0 : static_cast<int>(cursor); index < count; ++index) {
                nw_bss_info b{};
                if (nw_wifi_bss_get(index, &b)) break;
                if (rq.type == Current && memcmp(s.bssid, b.bssid, 6)) continue;
                if (rq.type == Result && b.age_ms > 60000) continue;
                if (!fillResult(buffer.bss, b, rq.length, now)) continue;
                if (rq.type == Current) buffer.bss.rssi = s.signal_dbm;
                else cursor = static_cast<unsigned>(index) + 1;
                length = sizeof(ScanResult);
                return 0;
            }
            if (rq.type == Current) return ENOENT;
            cursor = 0;
            return EIO; // Apple80211 end of scan results
        }
        default: return EOPNOTSUPP;
    }
    return 0;
}

int wireless(ifnet_t interface, bool write, Request &rq) {
    // Restrict radio commands and private station data to privileged callers.
    if (proc_suser(current_proc())) return EPERM;
    auto *buffer = static_cast<Buffer *>(IOMallocData(sizeof(Buffer)));
    if (!buffer) return ENOMEM;
    memset(buffer, 0, sizeof(Buffer));
    const size_t size = rq.length < sizeof(Buffer) ? rq.length : sizeof(Buffer);
    size_t length = 0;
    int error = 0;
    if (write && size) error = copyin(rq.address, buffer, size);
    if (!error) {
        Guard guard;
        if (interface != active) error = ENXIO;
        else if (write) error = set(rq, *buffer, size);
        else error = get(rq, *buffer, length);
    }
    if (!error && length) {
        if (!size || !rq.address) error = EINVAL;
        else error = copyout(buffer, rq.address, size < length ? size : length);
        if (!error && (rq.type == Ssid || rq.type == Bssid || rq.type == Caps))
            rq.length = static_cast<uint32_t>(length);
    }
    if (write) wipe(buffer, sizeof(Buffer));
    IOFreeData(buffer, sizeof(Buffer));
    return error;
}

int ioctl(ifnet_t interface, unsigned long command, void *data) {
    switch (command) {
        case setWireless: case getWireless:
            return data ? wireless(interface, command == setWireless, *static_cast<Request *>(data)) : EINVAL;
        case SIOCGIFMEDIA: {
            auto &media = *static_cast<ifmediareq *>(data);
            const int mode = IFM_IEEE80211 | IFM_AUTO;
            media.ifm_current = media.ifm_active = mode;
            media.ifm_mask = 0;
            media.ifm_status = IFM_AVALID | ((ifnet_flags(interface) & IFF_RUNNING) ? IFM_ACTIVE : 0);
            if (media.ifm_count > 0 && media.ifm_ulist &&
                copyout(&mode, reinterpret_cast<user_addr_t>(media.ifm_ulist), sizeof(mode))) return EFAULT;
            media.ifm_count = 1;
            return 0;
        }
        case SIOCSIFMTU: {
            const int mtu = static_cast<ifreq *>(data)->ifr_mtu;
            if (mtu < 68 || mtu > 1500) return EINVAL;
            return ifnet_set_mtu(interface, static_cast<uint32_t>(mtu));
        }
        case SIOCSIFFLAGS: case SIOCADDMULTI: case SIOCDELMULTI: case SIOCSIFADDR: return 0;
        default: return EOPNOTSUPP;
    }
}
} // namespace

void observeLog(const char *line) {
    if (line && !strcmp(line, generatedAddress))
        __atomic_store_n(&generated, true, __ATOMIC_RELEASE);
}

const nw_wifi_events &events() {
    static const nw_wifi_events callbacks{
        [] { scanned = true; },
        [](int result) { completed = true; resultCode = result; },
        [](int reason) { lost = true; reasonCode = reason; },
        [](const uint8_t *bytes, size_t length) {
            if (bytes) input(const_cast<uint8_t *>(bytes), length,
                [](void *context, size_t offset, void *dst, size_t count) -> int {
                    memcpy(dst, static_cast<uint8_t *>(context) + offset, count);
                    return 0;
                });
        },
        [] { if (device) receive.flush(device); },
        input,
        [](const nw_wifi_status *) { changed = true; }
    };
    return callbacks;
}

void service() {
    if (!device) return;
    nw_wifi_status s{};
    AssociationEvent reply{};
    {
        Guard guard;
        nw_wifi_status_get(&s);
        if (scanned) cursor = 0;
        if (joining && (completed || s.state < NW_STA_AUTH)) {
            joining = false;
            association = completed ? completion(resultCode, s) : Failed;
            reply.valid = 1;
            reply.result = association;
            memcpy(reply.attempts[0], s.bssid, 6);
        }
        if (!joining && !authorized(s) && association == Authorized) association = Failed;
    }
    if (powered != (s.state != NW_STA_OFF)) {
        powered = s.state != NW_STA_OFF;
        event(1);
    }
    if (scanned) {
        IOLog("NX769J en0 scan completed bss=%d\n", nw_wifi_bss_count());
        event(10);
    }
    if (reply.valid) {
        IOLog("NX769J en0 association result=%u\n", reply.result);
        event(9, &reply, sizeof(reply));
    }
    if (lost) link(false, s);
    link(authorized(s), s);
    if (linked) receive.flush(device);
    else receive.discard();
    scanned = changed = completed = lost = false;
}

int attach(void (*wake)()) {
    if (!wake) return EINVAL;
    if (gate) return EBUSY;
    nw_wifi_status s{};
    nw_wifi_status_get(&s);
    if (!validStation(s.mac, __atomic_load_n(&generated, __ATOMIC_ACQUIRE)))
        return EADDRNOTAVAIL;
    gate = IOLockAlloc();
    if (!gate) return ENOMEM;
    static const uint8_t broadcast[6] = {255, 255, 255, 255, 255, 255};
    ifnet_init_eparams p{};
    p.ver = IFNET_INIT_CURRENT_VERSION;
    p.len = sizeof(p);
    p.flags = IFNET_INIT_LEGACY | IFNET_INIT_NX_NOAUTO;
    p.name = "en";
    p.unit = 0;
    p.family = IFNET_FAMILY_ETHERNET;
    p.subfamily = IFNET_SUBFAMILY_WIFI;
    p.type = IFT_ETHER;
    p.output = output;
    p.demux = ether_demux;
    p.add_proto = ether_add_proto;
    p.del_proto = ether_del_proto;
    p.check_multi = ether_check_multi;
    p.framer = ether_frameout;
    p.ioctl = ioctl;
    p.event = [](ifnet_t, const kev_msg *) {};
    p.broadcast_addr = broadcast;
    p.broadcast_len = sizeof(broadcast);
    ifnet_t interface = nullptr;
    int error = ifnet_allocate_extended(&p, &interface);
    if (error || !interface) return error ? error : ENOMEM;
    // XNU records the permanent address only when passed at attach time.
    sockaddr_dl address{};
    address.sdl_len = sizeof(address);
    address.sdl_family = AF_LINK;
    address.sdl_type = IFT_ETHER;
    address.sdl_alen = sizeof(s.mac);
    memcpy(address.sdl_data, s.mac, sizeof(s.mac));
    error = ifnet_set_mtu(interface, 1500);
    if (!error) error = ifnet_set_hdrlen(interface, 14);
    if (!error) error = ifnet_set_addrlen(interface, 6);
    if (!error) error = ifnet_set_flags(interface, IFF_BROADCAST | IFF_SIMPLEX | IFF_MULTICAST, 0xffff);
    if (!error) error = ifnet_attach(interface, &address);
    if (error) {
        ifnet_release(interface);
        return error;
    }
    device = interface;
    error = bpf_attach(interface, DLT_EN10MB, 14, nullptr, nullptr);
    if (!error) error = ifnet_set_flags(interface, IFF_UP, IFF_UP);
    if (!error) {
        Guard guard;
        signalWorker = wake;
        powered = s.state != NW_STA_OFF;
        active = interface;
    }
    if (!error && !registry.start(s.mac)) error = EIO;
    if (error) detach();
    return error;
}

void detach() {
    if (!device) return;
    {
        Guard guard;
        active = nullptr;
    }
    link(false, {});
    registry.stop();
    receive.discard();
    const int error = ifnet_detach(device);
    if (error) IOLog("NX769J en0 detach error=%d\n", error);
    ifnet_release(device);
    device = nullptr;
}
} // namespace nx_wifi::net
