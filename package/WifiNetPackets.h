// SPDX-License-Identifier: BSD-2-Clause-Patent
// The production path and the owning mbuf host fixture use these same routines.
#pragma once
#include "WifiNet.h"

namespace nx_wifi::net {
namespace {
int driverError(int result) {
    // The shim uses Linux errno values. The BSD entry points return Darwin errno.
    switch (result) {
        case 0: return 0;
        case -12: return ENOMEM;
        case -22: return EINVAL;
        case -100: return ENETDOWN;
        case -105: return ENOBUFS;
        default: return EIO;
    }
}

struct Receive {
    mbuf_t head, tail;
    uint32_t packets, bytes;

    void discard() {
        if (head) mbuf_freem_list(head);
        *this = {};
    }

    void flush(ifnet_t interface) {
        if (!head) return;
        ifnet_stat_increment_param stats{};
        stats.packets_in = packets;
        stats.bytes_in = bytes;
        // dlil.c takes ownership of the complete list even on error.
        if (ifnet_input_extended(interface, head, tail, &stats))
            ifnet_stat_increment_in(interface, 0, 0, packets);
        *this = {};
    }

    void input(ifnet_t interface, void *context, size_t length, nw_packet_reader read) {
        // Header plus two bytes of padding aligns the IP payload. All accepted
        // frames fit in one cluster. Never retain a borrowed skb after return.
        mbuf_t m = nullptr;
        unsigned chunks = 1;
        if (!read || length < 14 || length > 2000 ||
            mbuf_allocpacket(MBUF_DONTWAIT, length + 2, &chunks, &m)) {
            ifnet_stat_increment_in(interface, 0, 0, 1);
            return;
        }
        auto *frame = static_cast<uint8_t *>(mbuf_data(m)) + 2;
        if (mbuf_next(m) || mbuf_setdata(m, frame, length) ||
            read(context, 0, frame, length) || mbuf_pkthdr_setrcvif(m, interface)) {
            mbuf_freem(m);
            ifnet_stat_increment_in(interface, 0, 0, 1);
            return;
        }
        mbuf_pkthdr_setlen(m, length);
        bpf_tap_in(interface, DLT_EN10MB, m, nullptr, 0);
        mbuf_pkthdr_setheader(m, frame);
        mbuf_adj(m, 14);
        mbuf_setnextpkt(m, nullptr);
        if (tail) mbuf_setnextpkt(tail, m);
        else head = m;
        tail = m;
        bytes += static_cast<uint32_t>(length);
        if (++packets == 64) flush(interface);
    }
};

int readPacket(void *context, size_t offset, void *out, size_t length) {
    return mbuf_copydata(static_cast<mbuf_t>(context), offset, length, out);
}

void releasePacket(void *context) {
    mbuf_freem(static_cast<mbuf_t>(context));
}

template<class Queue>
int transmit(ifnet_t interface, mbuf_t list, Queue queue) {
    if (!list) return EINVAL;
    uint32_t packets = 0, bytes = 0, errors = 0;
    int error = 0;
    while (list) {
        mbuf_t m = list;
        list = mbuf_nextpkt(m);
        mbuf_setnextpkt(m, nullptr);
        const size_t length = mbuf_pkthdr_len(m);
        int status = EMSGSIZE;
        if (length >= 14 && length <= 2000) {
            bpf_tap_out(interface, DLT_EN10MB, m, nullptr, 0);
            status = queue(m, length, readPacket, releasePacket);
        }
        if (status) {
            // nw_wifi_tx_packet transfers ownership only on acceptance.
            releasePacket(m);
            if (!error) error = status;
            ++errors;
        } else {
            ++packets;
            bytes += static_cast<uint32_t>(length);
        }
    }
    ifnet_stat_increment_out(interface, packets, bytes, errors);
    return error;
}
} // namespace
} // namespace nx_wifi::net
