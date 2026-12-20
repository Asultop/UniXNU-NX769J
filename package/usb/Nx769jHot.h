/* SPDX-License-Identifier: MIT
 * NX789J HOT1/HOTR framing. Bounded board controls only. Little endian wire. */
#pragma once
#include <stdint.h>
#include <stddef.h>

enum { NX_HOT_PING = 1, NX_HOT_STATUS = 0x7690, NX_HOT_SET = 0x7691 };
struct nx_hot_packet { uint32_t magic, op, seq, len, crc, value; };
struct nx_hot_reply { uint32_t magic, status, seq, len, crc, data[4]; };
struct nx_hot_reader { struct nx_hot_packet packet; unsigned used; };

static inline uint32_t nx_hot_crc(const void *src, unsigned size)
{
    const uint8_t *p = (const uint8_t *)src;
    uint32_t crc = ~0u;
    while (size--) {
        crc ^= *p++;
        for (unsigned i = 0; i < 8; ++i) crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1)));
    }
    return ~crc;
}

/* The reader never consumes bytes from a subsequent request. A bad length
 * closes the frame without allocating or skipping an untrusted byte count. */
static inline unsigned nx_hot_need(const struct nx_hot_reader *r)
{
    return r->used < 20 ? 20 - r->used : 24 - r->used;
}
static inline int nx_hot_complete(struct nx_hot_reader *r, unsigned n)
{
    if (n > nx_hot_need(r)) { r->used = 0; return 0; }
    r->used += n;
    if (r->used < 20 || (r->packet.len == 4 && r->used < 24)) return 0;
    r->used = 0;
    return 1;
}

/* One 64-bit mailbox store, with a nonzero sequence and two profile bits.
 * ACK always reports the value applied by the Goodix worker. */
static inline uint64_t nx_hot_handle(const struct nx_hot_packet *q, struct nx_hot_reply *out,
                                     int ready, uint64_t ack)
{
    uint64_t command = 0;
    uint32_t status = 0;
    if (q->magic != 0x31544f48u || q->len > 4 || (q->len && q->len != 4) ||
        nx_hot_crc(&q->value, q->len) != q->crc) status = 22;
    else if (q->op == NX_HOT_SET) {
        if (q->len != 4 || !q->seq || q->value > 3) status = 22;
        else if (!ready) status = 16;
        else command = ((uint64_t)q->seq << 32) | q->value;
    } else if (q->op != NX_HOT_PING && q->op != NX_HOT_STATUS) status = 45;
    else if (q->len) status = 22;
    *out = (struct nx_hot_reply){0x52544f48u, status, q->seq, 16, 0,
        {0x76900001u, (uint32_t)ready, (uint32_t)(ack >> 32), (uint32_t)ack}};
    out->crc = nx_hot_crc(out->data, out->len);
    return command;
}
