/* SPDX-License-Identifier: MIT
 * NX789J HOT1/HOTR framing. Bounded board controls only. Little endian wire. */
#pragma once
#include <stdint.h>
#include <stddef.h>

enum { NX_HOT_PING = 1, NX_HOT_STATUS = 0x7690, NX_HOT_SET = 0x7691 };
struct nx_hot_packet { uint32_t magic, op, seq, len, crc, value; };
struct nx_hot_reply { uint32_t magic, status, seq, len, crc, data[4]; };
struct nx_hot_reader { struct nx_hot_packet packet; unsigned used; };
enum { NX_HOT_HEADER = 20 };
_Static_assert(offsetof(struct nx_hot_packet, value) == NX_HOT_HEADER, "HOT1 header");
_Static_assert(offsetof(struct nx_hot_reply, data) == NX_HOT_HEADER, "HOTR header");

/* IEEE CRC32 with a 16-entry table. Initialize the running value with ~0u
 * and complement it only once, after the final fragment. */
static inline uint32_t nx_hot_update_crc(uint32_t crc, const void *src, unsigned size)
{
    const uint8_t *p = (const uint8_t *)src;
    static const uint32_t table[] = {
        0,          0x1db71064, 0x3b6e20c8, 0x26d930ac,
        0x76dc4190, 0x6b6b51f4, 0x4db26158, 0x5005713c,
        0xedb88320, 0xf00f9344, 0xd6d6a3e8, 0xcb61b38c,
        0x9b64c2b0, 0x86d3d2d4, 0xa00ae278, 0xbdbdf21c
    };
    while (size--) {
        crc ^= *p++;
        crc = (crc >> 4) ^ table[crc & 15];
        crc = (crc >> 4) ^ table[crc & 15];
    }
    return crc;
}
static inline uint32_t nx_hot_crc(const void *src, unsigned size)
{
    return ~nx_hot_update_crc(~0u, src, size);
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

/* One 64-bit mailbox store, with a nonzero sequence and a profile index.
 * ACK always reports the value applied by the Goodix worker. */
static inline uint64_t nx_hot_handle(const struct nx_hot_packet *q, struct nx_hot_reply *out,
                                     int ready, uint64_t ack)
{
    uint64_t command = 0;
    uint32_t status = 0;
    if (q->magic != 0x31544f48u || q->len > 4 || (q->len && q->len != 4) ||
        nx_hot_crc(&q->value, q->len) != q->crc) status = 22;
    else if (q->op == NX_HOT_SET) {
        if (q->len != 4 || !q->seq || q->value > 4) status = 22;
        else if (!ready) status = 16;
        else command = ((uint64_t)q->seq << 32) | q->value;
    } else if (q->op != NX_HOT_PING && q->op != NX_HOT_STATUS) status = 45;
    else if (q->len) status = 22;
    *out = (struct nx_hot_reply){0x52544f48u, status, q->seq, 16, 0,
        {0x76900001u, (uint32_t)ready, (uint32_t)(ack >> 32), (uint32_t)ack}};
    out->crc = nx_hot_crc(out->data, out->len);
    return command;
}
