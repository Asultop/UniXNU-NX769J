// SPDX-License-Identifier: BSD-2-Clause-Patent
// The local privileged kernel control used by Ath12kWifi/userspace/driver_sheng.c.
// As in caihong's PadAth12kCallbacks, the component owns decoding, queues,
// credentials and cfg80211 dispatch. Only socket callbacks enter concurrently.
#pragma once
#include <IOKit/IOLocks.h>
#include <sys/kern_control.h>
#include <sys/kern_control_private.h>
#include <sys/kpi_mbuf.h>
#include <sys/errno.h>
#include "nw_control_endpoint.h"

namespace nx_wifi::control {
namespace {
IOLock *lock;
kern_ctl_ref endpoint;
bool accepting, sending;
uint64_t session;
uint32_t unit;
void (*wakeWorker)();

struct Guard {
    Guard() { IOLockLock(lock); }
    ~Guard() { IOLockUnlock(lock); }
};

errno_t error(int status) {
    switch (status) {
        case NW_CONTROL_OK: return 0;
        case NW_CONTROL_INVALID: return EINVAL;
        case NW_CONTROL_BUSY: return EWOULDBLOCK;
        case NW_CONTROL_NOT_READY: return ENXIO;
        case NW_CONTROL_AUTH_FAILED: return EACCES;
        case NW_CONTROL_TIMED_OUT: return ETIMEDOUT;
        case NW_CONTROL_UNSUPPORTED: return EOPNOTSUPP;
        case NW_CONTROL_NO_MEMORY: return ENOBUFS;
        case NW_CONTROL_NOT_FOUND: return ENOENT;
        case NW_CONTROL_STALE: return ESTALE;
        default: return EIO;
    }
}

bool current(uint32_t id, void *info) {
    return accepting && session && id == unit && info == &session;
}

int send(void *, uint64_t id, const void *bytes, size_t length) {
    uint32_t target;
    {
        Guard guard;
        if (!accepting || !session || id != session) return NW_CONTROL_SEND_CLOSED;
        target = unit;
        sending = true;
    }
    // Never hold the adapter lock across a socket lock. Prevent reconnect
    // and unit reuse until this session's enqueuedata call has returned.
    const errno_t status = ctl_enqueuedata(endpoint, target, const_cast<void *>(bytes),
                                          length, CTL_DATA_EOR);
    Guard guard;
    sending = false;
    if (!status) return NW_CONTROL_SEND_OK;
    if (status == ENOBUFS || status == EWOULDBLOCK) return NW_CONTROL_SEND_AGAIN;
    return NW_CONTROL_SEND_CLOSED;
}

bool open() {
    lock = IOLockAlloc();
    if (!lock) return false;
    const nw_control_transport transport{nullptr, send, [](void *) { wakeWorker(); }};
    if (nw_wifi_control_transport_set(&transport)) return false;
    kern_ctl_reg reg{};
    static_assert(sizeof(NW_CONTROL_NAME) <= sizeof(reg.ctl_name));
    __builtin_memcpy(reg.ctl_name, NW_CONTROL_NAME, sizeof(NW_CONTROL_NAME));
    reg.ctl_flags = CTL_FLAG_PRIVILEGED | CTL_FLAG_REG_EXTENDED;
    reg.ctl_sendsize = 256 * 1024;
    reg.ctl_recvsize = 512 * 1024;
    reg.ctl_connect = [](kern_ctl_ref, sockaddr_ctl *address, void **info) -> errno_t {
        Guard guard;
        *info = nullptr;
        if (!accepting) return ENXIO;
        if (sending || session) return EBUSY;
        const int status = nw_wifi_control_attach(&session);
        if (status) return error(status);
        unit = address->sc_unit;
        *info = &session;
        return 0;
    };
    reg.ctl_disconnect = [](kern_ctl_ref, uint32_t id, void *info) -> errno_t {
        Guard guard;
        // XNU may report a disconnect after a failed connect.
        if (current(id, info)) {
            nw_wifi_control_detach(session);
            session = 0;
        }
        return 0;
    };
    reg.ctl_send = [](kern_ctl_ref, uint32_t id, void *info, mbuf_t packet, int) -> errno_t {
        errno_t status = ENXIO;
        {
            Guard guard;
            if (current(id, info)) {
                auto read = [](void *p, void *dst, size_t length) -> int {
                    return mbuf_copydata(static_cast<mbuf_t>(p), 0, length, dst);
                };
                status = error(nw_wifi_control_receive(session, mbuf_pkthdr_len(packet), read, packet));
            }
        }
        mbuf_freem(packet);
        return status;
    };
    reg.ctl_rcvd = [](kern_ctl_ref, uint32_t id, void *info, int) {
        Guard guard;
        if (current(id, info)) nw_wifi_control_writable(session);
    };
    reg.ctl_getopt = [](kern_ctl_ref, uint32_t id, void *info, int option, void *out,
                        size_t *length) -> errno_t {
        Guard guard;
        if (!current(id, info)) return ENXIO;
        if (option != NW_CONTROL_GET_SESSION) return ENOPROTOOPT;
        if (!length) return EINVAL;
        const bool fits = out && *length >= sizeof(session);
        *length = sizeof(session);
        if (!fits) return EMSGSIZE;
        __builtin_memcpy(out, &session, sizeof(session));
        return 0;
    };
    if (ctl_register(&reg, &endpoint)) return false;
    Guard guard;
    accepting = true;
    return true;
}

void close() {
    if (!lock) return;
    {
        Guard guard;
        accepting = false;
        if (session) nw_wifi_control_detach(session);
        session = 0;
    }
    // A connected client can keep the local endpoint registered. Leave the
    // boot-lifetime lock and deny all further callbacks into the driver.
    if (endpoint && !ctl_deregister(endpoint)) endpoint = nullptr;
}
} // namespace
} // namespace nx_wifi::control
