// SPDX-License-Identifier: BSD-2-Clause-Patent
// QRTR v1 router for one point-to-point modem transport. The caller owns the
// GLINK FIFO and supplies only a transmit function. Start allocates the
// packet buffer. Stop releases it. The router performs no MMIO or signalling.
#pragma once

#include <stddef.h>
#include <stdint.h>
#include <sys/redwood_qrtr.h>

#ifdef __cplusplus
extern "C" {
#endif

#define REDWOOD_QRTR_MAX_PAYLOAD 8192u
#define REDWOOD_QRTR_HEADER_BYTES 32u
#define REDWOOD_QRTR_NODE_BCAST 0xffffffffu
#define REDWOOD_QRTR_PORT_CONTROL 0xfffffffeu
#define REDWOOD_QRTR_PORT_FIRST 0x4000u
#define REDWOOD_QRTR_PORT_LAST 0x7fffu

struct redwood_qrtr_endpoint {
    void *context;
    // 0, or a positive errno. The callback must retain the bytes only for the
    // duration of the call and must not call this router recursively.
    int (*transmit)(void *context, const void *bytes, size_t length);
};

struct redwood_qrtr_router_stats {
    uint64_t tx_packets;
    uint64_t tx_errors;
    uint64_t rx_packets;
    uint64_t rx_errors;
    uint64_t servers_added;
    uint64_t servers_removed;
    uint64_t data_rx;
    uint64_t data_tx;
};

// Start after the GLINK IPCRTR link is ready. One router instance is supported.
// start() emits one control-port HELLO. Serialize all calls on the GLINK owner
// thread. Release every QMI handle before stop(). Callbacks may connect and
// send, but must not re-enter receive(), close, change lookups or stop().
int redwood_qrtr_router_start(const struct redwood_qrtr_endpoint *endpoint, uint32_t local_node);
void redwood_qrtr_router_stop(void);
bool redwood_qrtr_router_active(void);

// Decode one complete four-byte-aligned GLINK packet. Returns zero or negative
// errno. Malformed packets do not change the peer, services or callback state.
// On confirmation failure the caller can retry before delivery.
int redwood_qrtr_router_receive(const void *bytes, size_t length);

// The returned table can be installed with redwood_qmi_set_transport().
const struct redwood_qrtr_ops *redwood_qrtr_router_transport(void);
const struct redwood_qrtr_router_stats *redwood_qrtr_router_statistics(void);

#ifdef __cplusplus
}
#endif
