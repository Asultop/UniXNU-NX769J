// SPDX-License-Identifier: BSD-2-Clause-Patent
// QRTR v1 over one GLINK IPCRTR channel. The name service is local to the AP.
#include <sys/redwood_qrtr_router.h>
#include "MpssBuffers.h"
#ifdef KERNEL
#include <sys/errno.h>
#else
#include <errno.h>
#endif
#include <string.h>

#define MAX_PORTS 16u
#define MAX_LOOKUPS 64u
#define MAX_SERVERS 64u
#define CTRL REDWOOD_QRTR_PORT_CONTROL
#define BCAST REDWOOD_QRTR_NODE_BCAST
#define HEADER REDWOOD_QRTR_HEADER_BYTES

enum packet_type {
    DATA = 1, HELLO = 2, BYE = 3, NEW_SERVER = 4, DEL_SERVER = 5,
    DEL_CLIENT = 6, RESUME_TX = 7, PING = 9,
};

struct redwood_qrtr_port {
    redwood_qrtr_receive_t receive;
    redwood_qrtr_server_t server;
    void *context;
    uint32_t id;
    uint32_t service, instance_word;
    void (*removed)(void *, uint32_t);
};

struct lookup {
    struct redwood_qrtr_port *port;
    uint32_t service;
    uint32_t instance_word;
};

struct server {
    uint32_t service;
    uint32_t instance_word;
    uint32_t port;
};

static struct {
    struct redwood_qrtr_endpoint endpoint;
    struct redwood_qrtr_port ports[MAX_PORTS];
    struct lookup lookups[MAX_LOOKUPS];
    struct server servers[MAX_SERVERS];
    struct redwood_qrtr_router_stats stats;
    uint32_t local_node;
    uint32_t remote_node;
    uint32_t next_port;
    bool active;
    bool remote_known;
    uint8_t *tx;
} router;

static uint32_t
get_le32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 |
        (uint32_t)p[3] << 24;
}

static void
put_le32(uint8_t *p, uint32_t value)
{
    p[0] = (uint8_t)value;
    p[1] = (uint8_t)(value >> 8);
    p[2] = (uint8_t)(value >> 16);
    p[3] = (uint8_t)(value >> 24);
}

static size_t
aligned_size(size_t length)
{
    return (length + 3u) & ~(size_t)3u;
}

static int
transmit_packet(uint32_t type, uint32_t src_port, uint32_t dst_node,
    uint32_t dst_port, const void *payload, size_t length)
{
    const size_t padded = aligned_size(length);
    put_le32(router.tx + 0, 1u);
    put_le32(router.tx + 4, type);
    put_le32(router.tx + 8, router.local_node);
    put_le32(router.tx + 12, src_port);
    put_le32(router.tx + 16, 0u);
    put_le32(router.tx + 20, (uint32_t)length);
    put_le32(router.tx + 24, dst_node);
    put_le32(router.tx + 28, dst_port);
    memcpy(router.tx + HEADER, payload, length);
    memset(router.tx + HEADER + length, 0, padded - length);
    ++router.stats.tx_packets;
    int error = router.endpoint.transmit(router.endpoint.context, router.tx,
        HEADER + padded);
    if (error) {
        ++router.stats.tx_errors;
    }
    return error;
}

static int
send_control(uint32_t type, uint32_t src_port, uint32_t dst_node,
    uint32_t dst_port, uint32_t client_port)
{
    uint8_t payload[20] = {0};
    put_le32(payload, type);
    if (client_port) {
        put_le32(payload + 4, router.local_node);
        put_le32(payload + 8, client_port);
    }
    return transmit_packet(type, src_port, dst_node, dst_port, payload, sizeof(payload));
}

static bool
data_port(uint32_t id)
{
    return id != 0 && id != 0xffffu && id < CTRL;
}

static struct redwood_qrtr_port *
find_port(uint32_t id)
{
    for (unsigned i = 0; i < MAX_PORTS; ++i) {
        if (router.ports[i].id == id) {
            return &router.ports[i];
        }
    }
    return NULL;
}

static bool
valid_port(const struct redwood_qrtr_port *port)
{
    for (unsigned i = 0; i < MAX_PORTS; ++i) {
        if (&router.ports[i] == port) {
            return port->id != 0;
        }
    }
    return false;
}

static void
notify_lookup(const struct lookup *lookup, bool arrived, const struct server *server)
{
    struct redwood_qrtr_port *port = lookup->port;
    if (port && port->server && lookup->service == server->service &&
        (!lookup->instance_word || lookup->instance_word == server->instance_word)) {
        port->server(port->context, arrived, server->service, server->instance_word & 0xffu,
            server->instance_word >> 8, router.remote_node, server->port);
    }
}

static void
notify_service(bool arrived, const struct server *server)
{
    for (unsigned i = 0; i < MAX_LOOKUPS; ++i) {
        notify_lookup(&router.lookups[i], arrived, server);
    }
}

static void
remove_server(struct server *server)
{
    notify_service(false, server);
    ++router.stats.servers_removed;
    *server = (struct server){0};
}

static int
update_server(bool add, struct server incoming)
{
    struct server *slot = NULL;
    for (unsigned i = 0; i < MAX_SERVERS; ++i) {
        struct server *current = &router.servers[i];
        if (current->port == incoming.port) {
            bool same = current->service == incoming.service &&
                current->instance_word == incoming.instance_word;
            if (!add || same) {
                if (!add && same) {
                    remove_server(current);
                }
                return 0;
            }
            remove_server(current);
            slot = current;
            break;
        }
        if (!current->port) {
            slot = current;
        }
    }
    if (!add) {
        return 0;
    }
    if (slot == NULL) {
        return ENOSPC;
    }
    *slot = incoming;
    ++router.stats.servers_added;
    notify_service(true, slot);
    return 0;
}

static void
remove_client(uint32_t id)
{
    for (unsigned i = 0; i < MAX_PORTS; ++i) {
        struct redwood_qrtr_port *p = &router.ports[i];
        if (p->removed) p->removed(p->context, id);
    }
}

static void
remote_lost(void)
{
    if (router.remote_known) remove_client(0);
    router.remote_known = false;
    for (unsigned i = 0; i < MAX_SERVERS; ++i) {
        if (router.servers[i].port) {
            remove_server(&router.servers[i]);
        }
    }
}

static struct redwood_qrtr_port *
router_open(redwood_qrtr_receive_t receive, redwood_qrtr_server_t server, void *context)
{
    if (!router.active) {
        return NULL;
    }
    for (unsigned i = 0; i < MAX_PORTS; ++i) {
        struct redwood_qrtr_port *port = &router.ports[i];
        if (!port->id) {
            uint32_t id;
            do {
                id = router.next_port++;
                if (router.next_port > REDWOOD_QRTR_PORT_LAST) {
                    router.next_port = REDWOOD_QRTR_PORT_FIRST;
                }
            } while (find_port(id));
            *port = (struct redwood_qrtr_port){
                .receive = receive, .server = server, .context = context, .id = id
            };
            return port;
        }
    }
    return NULL;
}

static int
router_send(struct redwood_qrtr_port *port, uint32_t node, uint32_t to_port,
    const void *data, size_t length)
{
    if (!valid_port(port) || !data || !length || length > REDWOOD_QRTR_MAX_PAYLOAD ||
        !data_port(to_port)) {
        return EINVAL;
    }
    if (!router.remote_known || router.remote_node != node) {
        return ENOTCONN;
    }
    int error = transmit_packet(DATA, port->id, node, to_port, data, length);
    if (!error) {
        ++router.stats.data_tx;
    }
    return error;
}

static int
router_lookup(struct redwood_qrtr_port *port, uint32_t service, uint32_t version,
    uint32_t instance)
{
    if (!valid_port(port) || !service || version > 0xffu || instance > 0xffffffu) {
        return EINVAL;
    }
    uint32_t word = (instance << 8) | version;
    struct lookup *slot = NULL;
    for (unsigned i = 0; i < MAX_LOOKUPS; ++i) {
        struct lookup *lookup = &router.lookups[i];
        if (lookup->port == port && lookup->service == service &&
            lookup->instance_word == word) {
            return 0;
        }
        if (!lookup->port) {
            slot = lookup;
        }
    }
    if (!slot) {
        return ENOSPC;
    }
    *slot = (struct lookup){port, service, word};
    for (unsigned i = 0; i < MAX_SERVERS; ++i) {
        notify_lookup(slot, true, &router.servers[i]);
    }
    return 0;
}

static int
router_publish(struct redwood_qrtr_port *port, uint32_t service, uint32_t word,
    void (*removed)(void *, uint32_t))
{
    if (!valid_port(port) || !port->receive || !service || port->service || router.remote_known)
        return EINVAL;
    port->service = service;
    port->instance_word = word;
    port->removed = removed;
    return 0;
}

static int
announce(const struct redwood_qrtr_port *port, uint32_t type)
{
    uint8_t payload[20];
    put_le32(payload, type);
    put_le32(payload + 4, port->service);
    put_le32(payload + 8, port->instance_word);
    put_le32(payload + 12, router.local_node);
    put_le32(payload + 16, port->id);
    return transmit_packet(type, CTRL, router.remote_node, CTRL, payload, sizeof(payload));
}

static int
discover_peer(uint32_t node)
{
    router.remote_node = node;
    router.remote_known = true;
    for (unsigned i = 0; i < MAX_PORTS; ++i) {
        struct redwood_qrtr_port *port = &router.ports[i];
        if (port->service) {
            int rc = announce(port, NEW_SERVER);
            if (rc) return rc;
        }
    }
    return 0;
}

static void
router_close(struct redwood_qrtr_port *port)
{
    if (!valid_port(port)) {
        return;
    }
    for (unsigned i = 0; i < MAX_LOOKUPS; ++i) {
        if (router.lookups[i].port == port) {
            router.lookups[i].port = NULL;
        }
    }
    if (router.remote_known) {
        if (port->service) (void)announce(port, DEL_SERVER);
        (void)send_control(DEL_CLIENT, CTRL, router.remote_node, CTRL, port->id);
    }
    *port = (struct redwood_qrtr_port){0};
}

static const struct redwood_qrtr_ops transport = {
    .open = router_open,
    .send = router_send,
    .lookup = router_lookup,
    .close = router_close,
    .publish = router_publish,
};

int
redwood_qrtr_router_start(const struct redwood_qrtr_endpoint *endpoint, uint32_t local_node)
{
    if (!endpoint || !endpoint->transmit || router.active || !local_node || local_node >= CTRL) {
        return EINVAL;
    }
    memset(&router, 0, sizeof(router));
    router.tx = mpss_alloc(HEADER + REDWOOD_QRTR_MAX_PAYLOAD);
    if (!router.tx) return ENOMEM;
    router.endpoint = *endpoint;
    router.local_node = local_node;
    router.next_port = REDWOOD_QRTR_PORT_FIRST;
    int error = send_control(HELLO, CTRL, BCAST, CTRL, 0);
    router.active = !error;
    if (error) {
        mpss_free(router.tx, HEADER + REDWOOD_QRTR_MAX_PAYLOAD);
        router.tx = NULL;
        router.endpoint = (struct redwood_qrtr_endpoint){0};
    }
    return error;
}

void
redwood_qrtr_router_stop(void)
{
    router.active = false;
    remote_lost();
    mpss_free(router.tx, HEADER + REDWOOD_QRTR_MAX_PAYLOAD);
    router.tx = NULL;
    memset(router.ports, 0, sizeof(router.ports));
    memset(router.lookups, 0, sizeof(router.lookups));
    router.endpoint = (struct redwood_qrtr_endpoint){0};
}

bool
redwood_qrtr_router_active(void)
{
    return router.active;
}

static int
receive_packet(const uint8_t *packet, size_t length)
{
    if (!packet || length < HEADER || get_le32(packet) != 1u) {
        return EINVAL;
    }
    uint32_t type = get_le32(packet + 4);
    uint32_t src_node = get_le32(packet + 8);
    uint32_t src_port = get_le32(packet + 12);
    uint32_t confirm = get_le32(packet + 16);
    uint32_t size = get_le32(packet + 20);
    uint32_t dst_node = get_le32(packet + 24);
    uint32_t dst_port = get_le32(packet + 28);
    const uint8_t *payload = packet + HEADER;

    if (!size || size > REDWOOD_QRTR_MAX_PAYLOAD || length != HEADER + aligned_size(size) ||
        src_node >= CTRL || src_node == router.local_node || confirm > 1 ||
        (router.remote_known && src_node != router.remote_node) ||
        (dst_node != router.local_node && dst_node != BCAST)) {
        return EINVAL;
    }
    if (type == DATA) {
        if (!data_port(src_port) || !data_port(dst_port) || dst_node != router.local_node) {
            return EINVAL;
        }
        struct redwood_qrtr_port *port = find_port(dst_port);
        if (!port) {
            return ENOENT;
        }
        if (!router.remote_known) {
            return ENOTCONN;
        }
        if (confirm) {
            int error = send_control(RESUME_TX, dst_port, src_node, src_port, dst_port);
            if (error) {
                return error;
            }
        }
        ++router.stats.data_rx;
        if (port->receive) {
            port->receive(port->context, src_node, src_port, payload, size);
        }
        return 0;
    }
    if (size < 4 || get_le32(payload) != type || confirm) {
        return EINVAL;
    }
    if (type == RESUME_TX) {
        // We never request flow control. An unsolicited resume cannot grant credit.
        return size == 20 && get_le32(payload + 4) == src_node &&
            get_le32(payload + 8) == src_port && dst_node == router.local_node &&
            data_port(src_port) && data_port(dst_port) ? 0 : EINVAL;
    }
    if (src_port != CTRL || (dst_port != CTRL && dst_port != 0xffffu)) {
        return EINVAL;
    }
    switch (type) {
    case HELLO:
    case BYE:
    case PING:
        if (size != 4 && size != 20) {
            return EINVAL;
        }
        if (type == BYE) {
            remote_lost();
        } else if (type == HELLO) {
            return discover_peer(src_node);
        }
        return 0;
    case DEL_CLIENT:
        if (size != 20 || get_le32(payload + 4) != src_node ||
            !data_port(get_le32(payload + 8))) return EINVAL;
        if (router.remote_known) remove_client(get_le32(payload + 8));
        return 0;
    case NEW_SERVER:
    case DEL_SERVER: {
        if (size != 20) {
            return EINVAL;
        }
        struct server server = {get_le32(payload + 4), get_le32(payload + 8),
            get_le32(payload + 16)};
        uint32_t node = get_le32(payload + 12);
        if (type == NEW_SERVER && !server.service && !server.instance_word &&
            !node && !server.port) {
            return 0; // End of a service listing.
        }
        if (!server.service || node != src_node || !data_port(server.port)) {
            return EINVAL;
        }
        if (type == NEW_SERVER && !router.remote_known) {
            int rc = discover_peer(src_node);
            if (rc) return rc;
        }
        return update_server(type == NEW_SERVER, server);
    }
    default:
        return EINVAL;
    }
}

int
redwood_qrtr_router_receive(const void *bytes, size_t length)
{
    if (!router.active) {
        return -ENOTCONN;
    }
    int error = receive_packet(bytes, length);
    if (error) {
        ++router.stats.rx_errors;
    } else {
        ++router.stats.rx_packets;
    }
    return -error;
}

const struct redwood_qrtr_ops *
redwood_qrtr_router_transport(void)
{
    return &transport;
}

const struct redwood_qrtr_router_stats *
redwood_qrtr_router_statistics(void)
{
    return &router.stats;
}
