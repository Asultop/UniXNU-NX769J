// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J AP/MPSS native GLINK. One owner thread drives both QRTR and QMI.
#include "MpssSnapshot.h"
#include "MpssBuffers.h"
#include <sys/redwood_qmi.h>
#include <sys/redwood_qrtr_router.h>
#include <string.h>
#ifdef KERNEL
#include <sys/errno.h>
#else
#include <errno.h>
#endif

enum {
    Version = 0, VersionAck = 1, Open = 2, Close = 3, OpenAck = 4, Intent = 5,
    Done = 6, IntentReq = 7, IntentAck = 8, Data = 9, CloseAck = 11,
    Continuation = 12, ReadNotif = 13, DoneReuse = 14, Signals = 15,
    Reuse = 1, Local = 1, Reserve = 24, Ready = 2, Fault = 1 | 8 | 128,
    MaxPacket = REDWOOD_QRTR_HEADER_BYTES + REDWOOD_QRTR_MAX_PAYLOAD,
    MaxRemote = 64, MaxLocal = 3, QueueDepth = 8,
    Dms = 2, GetMode = 0x2d, GetPower = 0x26,
    ResponseMs = 2000, RefreshMs = 10000, FreshMs = 15000
};

struct remote_intent {
    uint32_t id, size;
    bool busy;
};

struct local_intent {
    uint8_t data[MaxPacket];
    uint32_t filled, left;
    bool offered;
};

// Largest response is a two-domain GET_DOMAIN_LIST, including QRTR padding.
struct outgoing {
    uint32_t size, offset, intent;
    uint8_t data[120];
};

struct dms_reply {
    struct qmi_response_type_v01 result;
    uint8_t value[2];
};

static struct {
    struct nx769j_mpss_io io;
    struct nx769j_mpss_sample sample;
    struct mpss_snapshot snap;
    struct nx769j_mpss_status status;
    uint64_t now, request_ms, cycle_ms, credit_ms;
    bool bound, version_sent, negotiated, opening, acked, remote_open;
    bool router, closing, pending, sent, power, sampled, credit_ack, credit_seen;
    uint32_t features, remote, queued, requested;
    struct remote_intent credits[MaxRemote];
    struct local_intent *slots;
    struct outgoing *queue;
    struct redwood_qrtr_port *locator, *rmtfs;
    uint32_t client, caller, allocation;
    int service_failure;
    struct qmi_handle handle;
    struct qmi_txn txn;
    struct dms_reply reply;
} edge;

static void
barrier(void)
{
#if defined(KERNEL) && defined(__aarch64__)
    __asm__ volatile("dmb osh" ::: "memory");
#else
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
}

static bool
owns(const struct nx769j_mpss_rings *rings)
{
    return edge.io.owns(edge.io.context, edge.io.generation, rings) == 1;
}

static int
read_word(void *context, uint32_t at, uint32_t *v)
{
    return edge.io.read32(context, at, v) == 1;
}

static uint32_t
used(uint32_t size, uint32_t tail, uint32_t head)
{
    return head >= tail ? head - tail : size - tail + head;
}

static int
sample_link(void)
{
    struct nx769j_mpss_sample old = edge.sample;
    struct nx769j_mpss_sample *s = &edge.sample;
    struct mpss_snapshot next = {0}, *last = &edge.snap;
    const struct nx769j_mpss_rings *r = &next.rings;
    if (!owns(NULL)) return EACCES;
    if (!nx769j_mpss_snapshot(read_word, edge.io.context, s, &next, last)) return EIO;
    if (s->slave & Fault) return ENOTCONN;
    if (old.input && (old.partition != s->partition || old.input != s->input ||
        old.features != s->features || old.flags != s->flags || old.slot != s->slot))
        return ENOTCONN;
    if (edge.status.ready && !(s->slave & Ready)) return ENOTCONN;
    if (!edge.status.ready && (s->slave & Ready) && !s->ready_edge) return EBUSY;
    edge.status.ready |= s->ready_edge;
    // The slave handover IRQ can arrive before or after Ready. Latch only
    // after a dated Ready transition on this authenticated endpoint.
    if (edge.status.ready && (s->slave & 4)) edge.status.handover = true;
    if (!s->rings_valid) {
        if (edge.bound) return ENOTCONN;
        edge.snap = next;
        return 0;
    }
    if (r->tx_size < 96 || r->rx_size < 80) return ENOSPC;
    if (!owns(r)) return EACCES;
    if (!edge.status.ready && (s->rx_pending || s->tx_pending)) return EBUSY;
    if (edge.bound) {
        // Only the peer may drain TX and fill RX between publications.
        if (memcmp(r, &last->rings, sizeof(*r)) || last->tx_head != next.tx_head ||
            last->rx_tail != next.rx_tail ||
            s->tx_pending > used(r->tx_size, last->tx_tail, last->tx_head) ||
            s->rx_pending < used(r->rx_size, last->rx_tail, last->rx_head)) return EIO;
    } else if (s->tx_pending || (edge.status.ready && next.rx_tail)) {
        return EBUSY;
    }
    edge.bound = true;
    edge.snap = next;
    barrier();
    return 0;
}

// The owner guarantees exclusive AP access. Check the live state again
// after reading a command and immediately before publishing a cursor.
static bool
current(void)
{
    const struct nx769j_mpss_sample *s = &edge.sample;
    const struct mpss_snapshot *p = &edge.snap;
    uint32_t slave, flags, head, tail;
    return edge.status.ready && edge.bound && owns(&p->rings) &&
        read_word(edge.io.context, s->input + 16, &flags) && flags == s->flags &&
        read_word(edge.io.context, s->input + 36 + 20 * s->slot, &slave) &&
        (slave & (Fault | Ready)) == Ready &&
        read_word(edge.io.context, p->rings.descriptor + 4, &head) && head == p->tx_head &&
        read_word(edge.io.context, p->rings.descriptor + 8, &tail) && tail == p->rx_tail;
}

#include "MpssServices.h"

static bool
write_word(uint32_t at, uint32_t v)
{
    return owns(&edge.snap.rings) && edge.io.write32(edge.io.context, at, v) == 1;
}

// No cursor reset. Publish a whole group of aligned commands or none.
// A failed store or doorbell is terminal and is never replayed in place.
static int
publish(const uint32_t *words, uint32_t bytes, uint32_t consume)
{
    struct mpss_snapshot *p = &edge.snap;
    const struct nx769j_mpss_rings *r = &p->rings;
    uint32_t head = p->tx_head, tail = (p->rx_tail + consume) % r->rx_size;
    if (bytes && bytes + Reserve + edge.sample.tx_pending > r->tx_size) return EAGAIN;
    if (!current()) return EIO;
    for (uint32_t i = 0; i < bytes / 4; ++i) {
        if (!write_word(r->tx + head, words[i])) return EIO;
        head = (head + 4) % r->tx_size;
    }
    barrier();
    if (!current()) return EIO;
    if (bytes && !write_word(r->descriptor + 4, head)) return EIO;
    p->tx_head = head;
    edge.sample.tx_pending += bytes;
    if (consume && !write_word(r->descriptor + 8, tail)) return EIO;
    p->rx_tail = tail;
    edge.sample.rx_pending -= consume;
    barrier();
    const struct nx769j_baseband_contract *c = &nx769j_baseband_sm8650;
    if (!owns(r) || edge.io.kick(edge.io.context, c->glink_mbox_client,
            c->glink_mbox_signal) != 1) return EIO;
    return 0;
}

static int
enqueue(void *context, const void *data, size_t bytes)
{
    if (context != &edge || edge.closing) return ENOTCONN;
    if (bytes > sizeof(edge.queue[0].data)) return EMSGSIZE;
    if (edge.queued == QueueDepth) return ENOBUFS;
    struct outgoing *pkt = &edge.queue[edge.queued++];
    pkt->offset = 0;
    pkt->size = (uint32_t)bytes;
    memcpy(pkt->data, data, bytes);
    return 0;
}

static void
cancel_request(void)
{
    if (!edge.pending) return;
    qmi_txn_cancel(&edge.txn);
    edge.pending = false;
    // There is at most one DMS request. Preserve queued control traffic.
    for (unsigned i = 0; i < edge.queued; i++)
        if (is_query(edge.queue[i].data, edge.queue[i].size)) edge.queue[i].size = 0;
}

static int
found_dms(struct qmi_handle *handle, struct qmi_service *service)
{
    struct nx769j_mpss_status *s = &edge.status;
    if (s->dms || service->service != Dms || service->version != 1) return -EINVAL;
    int rc = redwood_qmi_connect(handle->sock, service->node, service->port);
    if (rc) return rc;
    s->node = service->node;
    s->port = service->port;
    s->version = service->version;
    s->instance = service->instance;
    s->dms = true;
    return 0;
}

static void
lost_dms(struct qmi_handle *handle, struct qmi_service *service)
{
    struct nx769j_mpss_status *s = &edge.status;
    if (handle != &edge.handle || service->node != s->node || service->port != s->port) return;
    cancel_request();
    s->node = s->port = s->version = s->instance = 0;
    s->mode_valid = s->power_valid = s->dms = false;
    s->mode = s->power_flags = s->battery_level = 0;
    s->mode_ms = s->power_ms = 0;
    edge.sampled = edge.power = false;
}

static int
attach_router(void)
{
    const struct redwood_qrtr_endpoint endpoint = {&edge, enqueue};
    static const struct qmi_ops ops = {.new_server = found_dms, .del_server = lost_dms};
    int rc = redwood_qrtr_router_start(&endpoint, nx769j_baseband_sm8650.qrtr_local_node);
    if (rc) return rc;
    edge.router = true;
    rc = redwood_qmi_handle_init_on(&edge.handle, 256, &ops, NULL, redwood_qrtr_router_transport());
    if (!rc) rc = qmi_add_lookup(&edge.handle, Dms, 0, 0);
    if (rc) return -rc;
    rc = attach_services();
    if (rc) return rc;
    edge.status.channel = true;
    return 0;
}

// The generic decoder accepts extensions. For these two fixed replies also
// require exactly one result and one value, each with the expected width.
static bool
valid_reply(const uint8_t *packet, uint32_t bytes)
{
    if (bytes < REDWOOD_QRTR_HEADER_BYTES + QMI_HEADER_SIZE) return false;
    const uint8_t *qmi = packet + REDWOOD_QRTR_HEADER_BYTES;
    uint32_t left = qmi[5] | (uint32_t)qmi[6] << 8;
    if (left > bytes - REDWOOD_QRTR_HEADER_BYTES - QMI_HEADER_SIZE) return false;
    unsigned seen = 0;
    for (const uint8_t *t = qmi + QMI_HEADER_SIZE; left; ) {
        if (left < 3) return false;
        uint32_t n = t[1] | (uint32_t)t[2] << 8;
        if (n > left - 3) return false;
        if (t[0] == 1 || t[0] == 2) {
            if ((seen & t[0]) || n != (t[0] == 2 ? 4u : edge.power ? 2u : 1u)) return false;
            seen |= t[0];
        }
        t += n + 3;
        left -= n + 3;
    }
    return seen == 3 && !edge.reply.result.result && !edge.reply.result.error;
}

static void
finish_query(void)
{
    if (edge.power) {
        edge.sampled = true;
        edge.cycle_ms = edge.now;
    }
    edge.power = !edge.power;
}

static int
deliver(struct local_intent *slot)
{
    struct nx769j_mpss_status *s = &edge.status;
    // qmi_send_request() accepted the copy, but the peer cannot answer a
    // request that has yet to acquire an intent and reach the TX FIFO.
    if (edge.pending && !edge.sent && slot->filled >= REDWOOD_QRTR_HEADER_BYTES &&
        slot->data[4] == 1 && svc_u32(slot->data + 28) == REDWOOD_QRTR_PORT_FIRST) {
        ++s->rejected;
        return 0;
    }
    int rc = redwood_qrtr_router_receive(slot->data, slot->filled);
    if (edge.service_failure) return edge.service_failure;
    if (rc == -ENOBUFS || rc == -ENOSPC) return -rc;
    if (rc) ++s->rejected;
    else ++s->received;
    if (!edge.pending || !edge.txn.done) return 0;
    edge.pending = false;
    if (redwood_qmi_txn_wait_ms(&edge.txn, 0) < 0 || !valid_reply(slot->data, slot->filled)) {
        ++s->rejected;
    } else {
        ++s->replies;
        if (edge.power) {
            s->power_valid = true;
            s->power_ms = edge.now;
            s->power_flags = edge.reply.value[0];
            s->battery_level = edge.reply.value[1];
        } else {
            s->mode_valid = true;
            s->mode_ms = edge.now;
            s->mode = edge.reply.value[0];
        }
    }
    finish_query();
    return 0;
}

static int
query(void)
{
    static const struct qmi_elem_info mode[] = {
        {QMI_STRUCT, 1, sizeof(struct qmi_response_type_v01), NO_ARRAY, 2,
            offsetof(struct dms_reply, result), qmi_response_type_v01_ei},
        {QMI_UNSIGNED_1_BYTE, 1, 1, NO_ARRAY, 1, offsetof(struct dms_reply, value), NULL},
        {QMI_EOTI, 0, 0, NO_ARRAY, 0, 0, NULL}
    };
    static const struct qmi_elem_info power[] = {
        {QMI_STRUCT, 1, sizeof(struct qmi_response_type_v01), NO_ARRAY, 2,
            offsetof(struct dms_reply, result), qmi_response_type_v01_ei},
        {QMI_UNSIGNED_1_BYTE, 2, 1, STATIC_ARRAY, 1, offsetof(struct dms_reply, value), NULL},
        {QMI_EOTI, 0, 0, NO_ARRAY, 0, 0, NULL}
    };
    if (!edge.status.dms || edge.pending || edge.queued ||
        (edge.sampled && edge.now - edge.cycle_ms < RefreshMs)) return 0;
    edge.sampled = false;
    memset(&edge.reply, 0, sizeof(edge.reply));
    int rc = qmi_txn_init(&edge.handle, &edge.txn, edge.power ? power : mode, &edge.reply);
    if (rc < 0) return -rc;
    edge.pending = true;
    edge.sent = false;
    edge.request_ms = edge.now;
    return -qmi_send_request(&edge.handle, NULL, &edge.txn, edge.power ? GetPower : GetMode,
        0, NULL, NULL);
}

static uint32_t
command(unsigned cmd, uint32_t cid)
{
    return cmd | cid << 16;
}

static int
flush_queue(void)
{
    if (edge.requested) {
        if (!edge.credit_ack || !edge.credit_seen) return 0;
        edge.requested = 0;
    }
    while (edge.queued) {
        struct outgoing *pkt = edge.queue;
        if (pkt->size) {
            struct remote_intent *best = NULL;
            if (!pkt->offset) {
                for (unsigned i = 0; i < MaxRemote; ++i) {
                    struct remote_intent *c = &edge.credits[i];
                    if (!c->busy && c->size >= pkt->size && (!best || c->size < best->size))
                        best = c;
                }
                if (!best) {
                    uint32_t request[] = {command(IntentReq, Local), pkt->size};
                    int rc = publish(request, sizeof(request), 0);
                    if (rc) return rc;
                    edge.requested = pkt->size;
                    edge.credit_ack = edge.credit_seen = false;
                    edge.credit_ms = edge.now;
                    return 0;
                }
                pkt->intent = best->id;
            }
            const uint32_t capacity = (edge.snap.rings.tx_size - Reserve - 16u) & ~7u;
            uint32_t left = pkt->size - pkt->offset;
            uint32_t chunk = left < capacity ? left : capacity;
            uint32_t frame[4 + sizeof(pkt->data) / 4] = {
                command(pkt->offset ? Continuation : Data, Local), pkt->intent, chunk, left - chunk
            };
            memcpy(frame + 4, pkt->data + pkt->offset, chunk);
            int rc = publish(frame, 16 + ((chunk + 7) & ~7u), 0);
            if (rc) return rc;
            if (best) best->busy = true;
            pkt->offset += chunk;
            if (pkt->offset < pkt->size) continue;
            if (is_query(pkt->data, pkt->size)) edge.sent = true;
            ++edge.status.transmitted;
        }
        --edge.queued;
        memmove(edge.queue, edge.queue + 1, edge.queued * sizeof(*edge.queue));
    }
    return 0;
}

static int
progress(void)
{
    if (!edge.version_sent) {
        uint32_t ver[] = {command(Version, 1), edge.features};
        int rc = publish(ver, sizeof(ver), 0);
        if (rc) return rc;
        edge.version_sent = true;
    }
    if (!edge.negotiated) return 0;
    if (!edge.opening) {
        uint32_t open[] = {command(Open, Local), sizeof("IPCRTR"), 0, 0};
        memcpy(open + 2, "IPCRTR", sizeof("IPCRTR"));
        int rc = publish(open, sizeof(open), 0);
        if (rc) return rc;
        edge.opening = true;
    }
    if (edge.acked && edge.remote_open && !edge.router) {
        uint32_t offer[] = {command(Intent, Local), 2, MaxPacket, 1, MaxPacket, 2};
        int rc = publish(offer, sizeof(offer), 0);
        if (rc) return rc;
        edge.slots[0].offered = edge.slots[1].offered = true;
        return attach_router();
    }
    return 0;
}

static bool
peek(uint32_t offset, uint32_t *v)
{
    const struct mpss_snapshot *p = &edge.snap;
    return offset < edge.sample.rx_pending && read_word(edge.io.context,
        p->rings.rx + (p->rx_tail + offset) % p->rings.rx_size, v);
}

static int
take_credits(uint32_t count)
{
    if (!count || count > MaxRemote || 8 + count * 8 > edge.snap.rings.rx_size - 8)
        return EINVAL;
    if (edge.sample.rx_pending < 8 + count * 8) return EAGAIN;
    for (unsigned i = 0; i < count; ++i) {
        uint32_t size, id;
        if (!peek(8 + i * 8, &size) || !peek(12 + i * 8, &id)) return EIO;
        if (!size) return EINVAL;
        struct remote_intent *slot = NULL;
        for (unsigned k = 0; k < MaxRemote; ++k) {
            struct remote_intent *c = &edge.credits[k];
            if (!c->size) slot = c;
            else if (c->id == id) return EINVAL;
        }
        if (!slot) return ENOSPC;
        *slot = (struct remote_intent){id, size, false};
        if (edge.requested && size >= edge.requested) edge.credit_seen = true;
    }
    return publish(NULL, 0, 8 + count * 8);
}

static int
take_data(uint32_t cmd, uint32_t id)
{
    if (!edge.router || !id || id > MaxLocal) return EINVAL;
    struct local_intent *slot = &edge.slots[id - 1];
    if (!slot->offered || (cmd == Continuation) != !!slot->filled) return EINVAL;
    if (edge.sample.rx_pending < 16) return EAGAIN;
    uint32_t chunk, left;
    if (!peek(8, &chunk) || !peek(12, &left)) return EIO;
    if (!chunk || chunk > MaxPacket - slot->filled || left > MaxPacket - slot->filled - chunk ||
        (slot->filled && chunk + left != slot->left)) return EINVAL;
    uint32_t bytes = 16 + ((chunk + 7) & ~7u);
    if (bytes > edge.snap.rings.rx_size - 8) return EINVAL;
    if (bytes > edge.sample.rx_pending) return EAGAIN;
    for (uint32_t i = 0; i < chunk; i += 4) {
        uint32_t word;
        if (!peek(16 + i, &word)) return EIO;
        memcpy(slot->data + slot->filled + i, &word, chunk - i < 4 ? chunk - i : 4);
    }
    // Reserve DONE and, without reuse, the replacement intent together.
    const bool reuse = edge.features & Reuse;
    uint32_t done[] = {command(reuse ? DoneReuse : Done, Local), id,
        command(Intent, Local), 1, MaxPacket, id};
    int rc = publish(done, left ? 0 : reuse ? 8 : sizeof(done), bytes);
    if (rc) return rc;
    slot->filled += chunk;
    slot->left = left;
    if (!left) {
        rc = deliver(slot);
        slot->filled = 0;
    }
    return rc;
}

static int
take_open(uint32_t cid, uint32_t length)
{
    uint32_t n = length & 0xffff;
    if (!edge.negotiated || n < 2 || n > 64 || n > edge.snap.rings.rx_size - 16)
        return EINVAL;
    uint32_t bytes = 8 + ((n + 7) & ~7u);
    if (bytes > edge.sample.rx_pending) return EAGAIN;
    uint32_t name[16];
    for (unsigned i = 0; i < n; i += 4)
        if (!peek(8 + i, &name[i / 4])) return EIO;
    if (((uint8_t *)name)[n - 1] || (edge.remote_open && cid == edge.remote)) return EINVAL;
    // An exclusive owner drains other channel advertisements without binding.
    if (n != sizeof("IPCRTR") || memcmp(name, "IPCRTR", sizeof("IPCRTR")))
        return publish(NULL, 0, bytes);
    if (edge.remote_open) return EINVAL;
    uint32_t ack[] = {command(OpenAck, cid), 0};
    int rc = publish(ack, sizeof(ack), bytes);
    if (rc) return rc;
    edge.remote = cid;
    edge.remote_open = true;
    return 0;
}

static int
receive_one(void)
{
    uint32_t first, arg;
    if (!peek(0, &first) || !peek(4, &arg)) return EIO;
    uint32_t cmd = first & 0xffff, cid = first >> 16;
    if (cmd == ReadNotif) return publish(NULL, 0, 8);
    if (cmd == Version || cmd == VersionAck) {
        if (cid != 1) return EINVAL;
        if (edge.remote_open || edge.acked) {
            if (cmd != VersionAck || arg != edge.features) return EINVAL;
            return publish(NULL, 0, 8);
        }
        uint32_t features = edge.features & arg;
        if (edge.negotiated && features != edge.features) return EINVAL;
        uint32_t answer[] = {command(cmd == Version ? VersionAck : Version, 1), features};
        bool repeat = cmd == VersionAck && arg != edge.features;
        int rc = publish(answer, cmd == Version || repeat ? 8 : 0, 8);
        if (rc) return rc;
        edge.features = features;
        edge.negotiated = !repeat;
        return 0;
    }
    if (cmd == Open) return take_open(cid, arg);
    if (cmd == OpenAck) {
        if (cid != Local || !edge.opening || edge.acked) return EINVAL;
        edge.acked = true;
        return publish(NULL, 0, 8);
    }
    if (cmd == Close) {
        uint32_t close[] = {command(CloseAck, cid), 0, command(Close, Local), 0};
        bool ours = edge.remote_open && cid == edge.remote;
        int rc = publish(close, ours ? 16 : 8, 8);
        return !rc && ours ? ENOTCONN : rc;
    }
    if (!edge.remote_open || cid != edge.remote) return EINVAL;
    switch (cmd) {
    case Intent:
        return take_credits(arg);
    case Data:
    case Continuation:
        return take_data(cmd, arg);
    case Done:
    case DoneReuse:
        if (cmd == DoneReuse && !(edge.features & Reuse)) return EINVAL;
        for (unsigned i = 0; i < MaxRemote; ++i) {
            struct remote_intent *c = &edge.credits[i];
            if (c->busy && c->id == arg) {
                if (edge.queued && edge.queue->offset && edge.queue->intent == arg) return EINVAL;
                c->busy = false;
                if (cmd == Done) c->size = 0;
                return publish(NULL, 0, 8);
            }
        }
        return EINVAL;
    case IntentReq: {
        struct local_intent *extra = &edge.slots[MaxLocal - 1];
        bool grant = arg && arg <= MaxPacket && !extra->offered && edge.router;
        uint32_t offer[] = {command(IntentAck, Local), grant,
            command(Intent, Local), 1, MaxPacket, MaxLocal};
        int rc = publish(offer, grant ? sizeof(offer) : 8, 8);
        if (!rc && grant) extra->offered = true;
        return rc;
    }
    case IntentAck:
        if (!edge.requested || edge.credit_ack || arg > 1) return EINVAL;
        if (!arg) return ENOBUFS;
        edge.credit_ack = true;
        return publish(NULL, 0, 8);
    case Signals:
        return publish(NULL, 0, 8);
    default:
        return EINVAL;
    }
}

void
nx769j_mpss_link_stop(void)
{
    edge.closing = true;
    cancel_request();
    if (edge.handle.sock) qmi_handle_release(&edge.handle);
    if (edge.router) redwood_qrtr_router_stop();
    mpss_free(edge.queue, QueueDepth * sizeof(*edge.queue));
    mpss_free(edge.slots, MaxLocal * sizeof(*edge.slots));
    memset(&edge, 0, sizeof(edge));
}

int
nx769j_mpss_link_start(const struct nx769j_mpss_io *io)
{
    if (edge.io.generation || redwood_qrtr_router_active()) return EBUSY;
    if (!io || !io->generation || !io->owns || !io->read32 || !io->write32 ||
        !io->kick || !nx769j_baseband_contract_valid(&nx769j_baseband_sm8650)) return EINVAL;
    edge.slots = mpss_alloc(MaxLocal * sizeof(*edge.slots));
    if (!edge.slots) return ENOMEM;
    edge.queue = mpss_alloc(QueueDepth * sizeof(*edge.queue));
    if (!edge.queue) {
        nx769j_mpss_link_stop();
        return ENOMEM;
    }
    edge.io = *io;
    edge.features = Reuse;
    int rc = sample_link();
    if (rc) nx769j_mpss_link_stop();
    return rc;
}

static int
run_poll(void)
{
    int rc = sample_link();
    if (rc || !edge.bound || !edge.status.ready) return rc;
    if (edge.status.rmtfs && !rmtfs_live()) return EACCES;
    if (edge.requested && edge.now - edge.credit_ms >= ResponseMs) return ETIMEDOUT;
    if (edge.pending && edge.now - edge.request_ms >= ResponseMs) {
        cancel_request();
        ++edge.status.timeouts;
        finish_query();
    }
    if (edge.now - edge.status.mode_ms >= FreshMs) edge.status.mode_valid = false;
    if (edge.now - edge.status.power_ms >= FreshMs) edge.status.power_valid = false;
    for (unsigned i = 0; i < 32; ++i) {
        rc = progress();
        if (rc) return rc;
        if (!edge.sample.rx_pending) break;
        rc = receive_one();
        if (rc == EAGAIN) break;
        if (rc) return rc;
    }
    rc = flush_queue();
    if (!rc) rc = query();
    if (!rc) rc = flush_queue();
    return rc;
}

int
nx769j_mpss_link_poll(uint64_t now_ms, struct nx769j_mpss_status *status)
{
    if (!status) return EINVAL;
    *status = (struct nx769j_mpss_status){0};
    if (!edge.io.generation) return ENOTCONN;
    if (now_ms < edge.now) {
        nx769j_mpss_link_stop();
        return EINVAL;
    }
    edge.now = now_ms;
    int rc = run_poll();
    if (rc && rc != EAGAIN) {
        nx769j_mpss_link_stop();
        return rc;
    }
    *status = edge.status;
    return 0;
}
