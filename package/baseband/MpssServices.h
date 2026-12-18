// SPDX-License-Identifier: BSD-2-Clause-Patent
// Private to the serialized MPSS link. All request fields are unaligned LE.
#pragma once

enum { Sector = 512, MaxVectors = 255, RmtInternal = 1, RmtMalformed = 2,
    PdMalformed = 1, PdUnsupported = 94, ResultEnd = QMI_HEADER_SIZE + 7 };

static uint16_t
svc_u16(const uint8_t *p)
{
    return p[0] | (uint16_t)p[1] << 8;
}

static uint32_t
svc_u32(const uint8_t *p)
{
    return svc_u16(p) | (uint32_t)svc_u16(p + 2) << 16;
}

static void
svc_put(uint8_t *p, uint32_t value, unsigned n)
{
    while (n--) {
        *p++ = (uint8_t)value;
        value >>= 8;
    }
}

static bool
is_query(const uint8_t *p, uint32_t n)
{
    return n >= REDWOOD_QRTR_HEADER_BYTES + QMI_HEADER_SIZE && p[4] == 1 &&
        p[REDWOOD_QRTR_HEADER_BYTES] == QMI_REQUEST;
}

struct svc_field {
    const uint8_t *p;
    unsigned len;
};

// Tags 1..4 and optional locator offset 0x10 (slot zero). Reject aliases,
// duplicate tags, trailing fragments and unknown fields before any transfer.
static bool
svc_parse(const uint8_t *p, size_t n, struct svc_field f[5], unsigned required, bool locator)
{
    if (n != svc_u16(p + 5)) return false;
    p += QMI_HEADER_SIZE;
    while (n) {
        if (n < 3) return false;
        unsigned id = p[0], len = svc_u16(p + 1);
        if (locator && id == 0x10) id = 0;
        else if (!id || id > required) return false;
        if (f[id].p || !len || len > n - 3) return false;
        f[id] = (struct svc_field){p + 3, len};
        n -= len + 3;
        p += len + 3;
    }
    for (unsigned i = 1; i <= required; ++i)
        if (!f[i].p) return false;
    return true;
}

static bool
svc_name(struct svc_field *f, unsigned max)
{
    if (f->len && !f->p[f->len - 1]) --f->len;
    if (!f->len || f->len > max) return false;
    for (unsigned i = 0; i < f->len; ++i)
        if (!f->p[i]) return false;
    return true;
}

#define SVC_MATCH(f, literal) ((f).len == sizeof(literal) - 1 && \
    !memcmp((f).p, literal, sizeof(literal) - 1))

// Official and HyperOS4 image/modemr.jsn and image/modem_oem/modemuo.jsn.
// SERVREG_LOCATOR 0x21 follows the NX769J kernel pdr_internal.h schema.
static unsigned
locator_answer(const uint8_t *p, size_t n, uint8_t *out, unsigned *length)
{
    struct svc_field f[5] = {0};
    if (svc_u16(p + 3) != 0x21) return PdUnsupported;
    if (!svc_parse(p, n, f, 1, true) || !svc_name(&f[1], 64) ||
        (f[0].p && f[0].len != 4)) return PdMalformed;
    uint32_t offset = f[0].p ? svc_u32(f[0].p) : 0;
    bool both = SVC_MATCH(f[1], "tms/servreg");
    bool root = both || SVC_MATCH(f[1], "gps/gps_service");
    bool oem = both || SVC_MATCH(f[1], "oempd/srv1");
    unsigned total = root + oem;
    uint8_t *list = out + ResultEnd + 10;
    const uint8_t metadata[] = {0x10, 2, 0, (uint8_t)total, 0, 0x11, 2, 0, 1, 0};
    memcpy(out + ResultEnd, metadata, sizeof(metadata));
    *length = ResultEnd + sizeof(metadata);
    if (offset >= total) return 0;

    uint8_t *entry = list + 4;
    list[0] = 0x12;
    list[3] = (uint8_t)(total - offset);
    for (unsigned i = 0; i < 2; ++i) {
        if (!(i ? oem : root)) continue;
        if (offset) {
            --offset;
            continue;
        }
        unsigned len = i ? sizeof("msm/modem/oem_pd") - 1 : sizeof("msm/modem/root_pd") - 1;
        *entry++ = (uint8_t)len;
        memcpy(entry, i ? "msm/modem/oem_pd" : "msm/modem/root_pd", len);
        entry += len;
        svc_put(entry, 180, 4);
        memset(entry + 4, 0, 5); // No service data in either JSN.
        entry += 9;
    }
    svc_put(list + 1, (uint32_t)(entry - list - 3), 2);
    *length = (unsigned)(entry - out);
    return 0;
}

static bool
rmtfs_live(void)
{
    const struct nx769j_rmtfs_grant *g = edge.io.rmtfs;
    if (!g || !g->live || !g->image || !g->window || g->file < NxRmtfsFs1 ||
        g->file > NxRmtfsFsc || !g->image_bytes || g->image_bytes % Sector ||
        g->window_bytes != nx769j_baseband_sm8650.rmtfs.size ||
        g->image_bytes > g->window_bytes || !g->physical || g->physical % 4096 ||
        g->window_bytes - 1 > UINT32_MAX - g->physical) return false;
    uintptr_t a = (uintptr_t)g->image, b = (uintptr_t)g->window;
    if (a > UINTPTR_MAX - g->image_bytes || b > UINTPTR_MAX - g->window_bytes ||
        (a < b + g->window_bytes && b < a + g->image_bytes)) return false;
    return g->live(edge.io.context, edge.io.generation, g) == 1;
}

static bool
granted_path(struct svc_field f)
{
    switch (edge.io.rmtfs->file) {
    case NxRmtfsFs1: return SVC_MATCH(f, "/boot/modem_fs1");
    case NxRmtfsFs2: return SVC_MATCH(f, "/boot/modem_fs2");
    case NxRmtfsFsg: return SVC_MATCH(f, "/boot/modem_fsg");
    case NxRmtfsFsc: return SVC_MATCH(f, "/boot/modem_fsc");
    }
    return false;
}
#undef SVC_MATCH

// Only absolute addresses in the last allocation are valid. Validate the
// entire vector before copying any byte. Never synthesize an absent sector.
static unsigned
rmtfs_read(const struct svc_field f[5])
{
    if (f[2].len != 1 || f[4].len != 1 || f[3].len > 1 + MaxVectors * 12 ||
        !f[3].p[0] || f[3].len != 1u + 12u * f[3].p[0]) return RmtMalformed;
    if (*f[2].p || *f[4].p || !edge.allocation) return RmtInternal;
    const struct nx769j_rmtfs_grant *g = edge.io.rmtfs;
    uint32_t remaining = edge.allocation;
    for (unsigned pass = 0; pass < 2; ++pass) {
        if (pass && (!current() || !rmtfs_live())) {
            edge.service_failure = EACCES;
            return RmtInternal;
        }
        const uint8_t *v = f[3].p + 1;
        for (unsigned i = 0; i < *f[3].p; ++i, v += 12) {
            uint32_t sector = svc_u32(v), address = svc_u32(v + 4), count = svc_u32(v + 8);
            uint32_t delta = address - g->physical;
            if (!pass) {
                if (!count || count > remaining / Sector ||
                    sector > g->image_bytes / Sector || count > g->image_bytes / Sector - sector ||
                    address < g->physical || delta % Sector || delta > edge.allocation - count * Sector)
                    return RmtInternal;
                remaining -= count * Sector;
            } else {
                memcpy(g->window + delta, g->image + sector * Sector, count * Sector);
            }
        }
    }
    barrier();
    return 0;
}

static unsigned
rmtfs_answer(uint32_t client, const uint8_t *p, size_t n, uint8_t *out, unsigned *length)
{
    unsigned msg = svc_u16(p + 3);
    struct svc_field f[5] = {0};
    if (msg < 1 || msg > 4) return RmtInternal;
    if (!svc_parse(p, n, f, msg == 3 ? 4 : msg == 4 ? 2 : 1, false)) return RmtMalformed;
    uint8_t *value = out + ResultEnd;
    if (msg == 1) { // OPEN
        if (!svc_name(&f[1], 255)) return RmtMalformed;
        if (!granted_path(f[1]) || (edge.client && client != edge.client)) return RmtInternal;
        if (!edge.client) {
            if (edge.caller == UINT32_MAX) return RmtInternal;
            ++edge.caller;
            edge.client = client;
        }
        value[0] = 0x10;
        svc_put(value + 1, 4, 2);
        svc_put(value + 3, edge.caller, 4);
        *length += 7;
        return 0;
    }
    if (f[1].len != 4 || (msg == 4 && f[2].len != 4)) return RmtMalformed;
    if (client != edge.client || svc_u32(f[1].p) != edge.caller) return RmtInternal;
    if (msg == 2) { // CLOSE
        edge.client = edge.allocation = 0;
        return 0;
    }
    if (msg == 3) return rmtfs_read(f);
    // ALLOC_BUFF returns a 64-bit LE address. IOVEC addresses are 32-bit.
    uint32_t size = svc_u32(f[2].p);
    if (!size || size > edge.io.rmtfs->window_bytes || size % Sector) return RmtInternal;
    edge.allocation = size;
    value[0] = 0x10;
    svc_put(value + 1, 8, 2);
    svc_put(value + 3, edge.io.rmtfs->physical, 8);
    *length += 11;
    return 0;
}

static void
service_receive(void *context, uint32_t node, uint32_t port, const void *data, size_t bytes)
{
    const uint8_t *p = data;
    const bool locator = context == &edge.locator;
    struct redwood_qrtr_port *local = locator ? edge.locator : edge.rmtfs;
    if (bytes < QMI_HEADER_SIZE || p[0] != QMI_REQUEST || svc_u16(p + 5) != bytes - QMI_HEADER_SIZE) {
        ++edge.status.service_errors;
        return;
    }
    if (!locator && (!current() || !rmtfs_live())) {
        edge.service_failure = EACCES;
        return;
    }
    uint8_t out[84] = {QMI_RESPONSE};
    _Static_assert(sizeof(out) + REDWOOD_QRTR_HEADER_BYTES <= sizeof(edge.queue->data), "QRTR reply");
    unsigned length = ResultEnd;
    memcpy(out + 1, p + 1, 4);
    unsigned error;
    if (locator) {
        ++edge.status.pd_queries;
        error = locator_answer(p, bytes - QMI_HEADER_SIZE, out, &length);
    } else {
        ++edge.status.rmtfs_requests;
        error = rmtfs_answer(port, p, bytes - QMI_HEADER_SIZE, out, &length);
    }
    if (edge.service_failure) return;
    if (error) ++edge.status.service_errors;
    svc_put(out + 5, length - QMI_HEADER_SIZE, 2);
    out[7] = 2;
    out[8] = 4;
    out[10] = !!error;
    svc_put(out + 12, error, 2);
    edge.service_failure = redwood_qrtr_router_transport()->send(local, node, port, out, length);
}

static void
client_removed(void *context, uint32_t port)
{
    (void)context;
    if (!port || port == edge.client) edge.client = edge.allocation = 0;
    for (unsigned i = 0; i < edge.queued; ++i) {
        struct outgoing *pkt = &edge.queue[i];
        if (!pkt->size || (port && svc_u32(pkt->data + 28) != port)) continue;
        if (pkt->offset) edge.service_failure = ENOTCONN;
        pkt->size = 0;
    }
}

static int
attach_services(void)
{
    const struct redwood_qrtr_ops *ops = redwood_qrtr_router_transport();
    edge.locator = ops->open(service_receive, NULL, &edge.locator);
    if (!edge.locator) return ENOSPC;
    int rc = ops->publish(edge.locator, 64, 0x101, client_removed);
    if (rc) return rc;
    edge.status.pd_mapper = true;
    if (!edge.io.rmtfs) return 0;
    if (!rmtfs_live()) return EACCES;
    edge.rmtfs = ops->open(service_receive, NULL, &edge.rmtfs);
    if (!edge.rmtfs) return ENOSPC;
    rc = ops->publish(edge.rmtfs, 14, 1, NULL);
    if (!rc) edge.status.rmtfs = true;
    return rc;
}
