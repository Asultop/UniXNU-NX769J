/* SPDX-License-Identifier: MIT
 * HOT1 on the observer's second ACM function. The only writable object is
 * the volatile, four-byte board profile. There is no filesystem access. */
#pragma once
#include "Nx769jHot.h"
#include "Dwc3.h"

enum {
    HotBegin = 2, HotChunk = 3, HotFinish = 4, HotGet = 5, HotRx = 11, HotTx = 12,
    HotCaps = 0x7692, HotLimit = 512 * 1024, HotBlock = DWC3_HOT_BYTES
};
#define HOT_PROFILE_NAME "nx769j/ui.profile"

struct nx_hot_stream {
    struct nx_hot_packet q;
    uint32_t session, header, bytes, crc, remain, out_bytes;
    uint32_t stage, used;
    uint8_t upload, bad_pattern, padding;
    uint64_t last;
    uint8_t payload[12 + sizeof(HOT_PROFILE_NAME)];
    uint8_t block[HotBlock];
};

static inline uint32_t hot_le32(const uint8_t *b)
{
    return b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
}

static inline int hot_name(const struct nx_hot_stream *s)
{
    return s->q.len == sizeof(s->payload) &&
        !__builtin_memcmp(s->payload + 12, HOT_PROFILE_NAME, sizeof(HOT_PROFILE_NAME));
}

static inline void hot_discard_upload(struct nx_hot_stream *s)
{
    s->upload = 0;
    s->stage = s->used = 0;
}

static inline void hot_response(struct nx_hot_stream *s, uint32_t error, uint32_t len,
                                uint32_t crc, const void *data)
{
    uint32_t words[5] = {0x52544f48u, error, s->q.seq, len, crc};
    __builtin_memcpy(s->block, words, sizeof(words));
    if (data && len) __builtin_memcpy(s->block + NX_HOT_HEADER, data, len);
    s->out_bytes = NX_HOT_HEADER + len;
}

/* A FINISH reply means the observer accepted the command. STATUS and GET
 * continue to reflect only XNU's independently published acknowledgement. */
static inline uint64_t hot_dispatch(struct nx_hot_stream *s, int ready, uint64_t ack)
{
    struct nx_hot_packet *q = &s->q;
    uint32_t result[4] = {0}, error = 0, size = 0;
    uint64_t command = 0;
    if (q->op != HotChunk && q->op != HotFinish) hot_discard_upload(s);
    if (q->op == NX_HOT_PING || q->op == NX_HOT_STATUS || q->op == NX_HOT_SET) {
        /* Preserve the R86 16-byte control body even for rejected requests. */
        struct nx_hot_reply reply;
        if (q->len == 4) q->value = hot_le32(s->payload);
        command = nx_hot_handle(q, &reply, ready, ack);
        __builtin_memcpy(s->block, &reply, sizeof(reply));
        s->out_bytes = sizeof(reply);
        return command;
    }
    if (q->crc != ~s->crc) error = 22;
    else if (q->op == HotCaps) {
        /* Empty requests are safe for an R86 observer to reject. */
        if (q->len) error = 22;
        else {
            result[0] = 0x76900002u;
            result[1] = (uint32_t)ready;
            result[2] = HotLimit;
            result[3] = HotBlock;
            size = sizeof(result);
        }
    } else if (!ready) error = 16;
    else if (q->op == HotRx) {
        if (!q->len || s->bad_pattern) error = 22;
        else {
            result[0] = q->len;
            size = 4;
        }
    } else if (q->op == HotTx) {
        uint32_t n = q->len == 4 ? hot_le32(s->payload) : 0;
        if (!n || n > HotLimit) error = 22;
        else {
            /* Align the repeating pattern to the payload, after HOTR.
             * Identical blocks follow because 4096 is a multiple of 256. */
            for (unsigned i = 0; i < HotBlock; ++i) s->block[i] = (uint8_t)(i - NX_HOT_HEADER);
            s->remain = n;
            s->crc = ~0u;
            return 0;
        }
    } else if (q->op == HotBegin) {
        /* <mode:u32=0, length:u64=4, name including one final NUL>. */
        if (!hot_name(s) || hot_le32(s->payload) || hot_le32(s->payload + 4) != 4 ||
            hot_le32(s->payload + 8)) error = 22;
        else s->upload = 1;
    } else if (q->op == HotChunk) {
        if (!s->upload || !q->len || q->len > 4 - s->used) error = 22;
        else {
            __builtin_memcpy((uint8_t *)&s->stage + s->used, s->payload, q->len);
            s->used += q->len;
            result[0] = s->used;
            size = 4;
        }
    } else if (q->op == HotFinish) {
        if (!q->seq || q->seq == (uint32_t)(ack >> 32) || !s->upload || s->used != 4 ||
            q->len != 4 || s->stage > 4 || hot_le32(s->payload) != nx_hot_crc(&s->stage, 4))
            error = 22;
        else command = ((uint64_t)q->seq << 32) | s->stage;
        hot_discard_upload(s);
    } else if (q->op == HotGet) {
        if (!hot_name(s) || hot_le32(s->payload + 4) || hot_le32(s->payload) > 4 ||
            !hot_le32(s->payload + 8)) error = 22;
        else {
            uint32_t off = hot_le32(s->payload), n = hot_le32(s->payload + 8);
            if (n > 4 - off) n = 4 - off;
            result[0] = 4;
            __builtin_memcpy(result + 2, (const uint8_t *)&ack + off, n);
            size = 8 + n;
        }
    } else error = 45;
    if (error) hot_discard_upload(s);
    hot_response(s, error, size, nx_hot_crc(result, size), result);
    return command;
}

/* A corrupt header loses byte boundaries. Stop this port until the next
 * DTR assertion instead of scanning an untrusted payload for another HOT1. */
static inline void hot_abort(struct nx_hot_stream *s, struct dwc3 *d)
{
    dwc3_hot_abort(d);
    __builtin_memset(s, 0, sizeof(*s));
    s->session = dwc3_hot_session(d);
}

/* Return to the watchdog and console on every invocation. At most one
 * DMA slot is consumed per poll. No allocation scales with host input. */
static inline uint64_t hot_step(struct nx_hot_stream *s, struct dwc3 *d, uint64_t now,
                                uint64_t hz, int ready, uint64_t ack)
{
    uint32_t generation = dwc3_hot_session(d);
    if (s->session != generation) {
        __builtin_memset(s, 0, sizeof(*s));
        s->session = generation;
    }
    if (!ready || now - s->last >= hz * 3) hot_discard_upload(s);
    if (now - s->last >= hz * 3 &&
        (s->header || s->out_bytes || s->remain || dwc3_hot_pending(d))) {
        hot_abort(s, d);
        return 0;
    }
    if (dwc3_hot_pending(d)) return 0;
    if (s->out_bytes) {
        unsigned n = s->out_bytes > HotBlock ? HotBlock : s->out_bytes;
        if (dwc3_hot_write(d, s->block, n, n == s->out_bytes)) {
            s->last = now;
            s->out_bytes -= n;
            if (s->out_bytes) {
                /* Replace the first header with the continuation bytes. */
                for (unsigned i = 0; i < NX_HOT_HEADER; ++i)
                    s->block[i] = (uint8_t)(i - NX_HOT_HEADER);
            }
        }
        return 0;
    }
    if (s->remain) {
        /* Each CRC pass covers complete 256-byte cycles except the last.
         * Leave room at the start of the block for the final HOTR header. */
        unsigned n = s->remain > HotBlock - 256 ? HotBlock - 256 : s->remain;
        s->crc = nx_hot_update_crc(s->crc, s->block + NX_HOT_HEADER, n);
        s->remain -= n;
        s->last = now;
        if (!s->remain) hot_response(s, 0, hot_le32(s->payload), ~s->crc, NULL);
        return 0;
    }
    if (s->header < NX_HOT_HEADER) {
        uint8_t *dst = (uint8_t *)&s->q + s->header;
        unsigned n = (unsigned)dwc3_hot_read(d, dst, NX_HOT_HEADER - s->header);
        if (!n) return 0;
        /* The host may append one NUL to terminate a full FS or HS packet.
         * A concatenated unpadded request still starts with 'H'. */
        if (s->padding && !*dst) {
            for (unsigned i = 1; i < n; ++i) dst[i - 1] = dst[i];
            --n;
        }
        s->padding = 0;
        s->last = now;
        s->header += n;
        if (s->header < NX_HOT_HEADER) return 0;
        if (s->q.magic != 0x31544f48u || s->q.len > HotLimit) {
            hot_abort(s, d);
            return 0;
        }
        s->bytes = s->bad_pattern = 0;
        s->crc = ~0u;
    }
    if (s->bytes < s->q.len) {
        unsigned n = s->q.len - s->bytes;
        n = (unsigned)dwc3_hot_read(d, s->block, n > HotBlock ? HotBlock : n);
        if (!n) return 0;
        s->last = now;
        s->crc = nx_hot_update_crc(s->crc, s->block, n);
        if (s->q.op == HotRx) {
            for (unsigned i = 0; i < n; ++i)
                if (s->block[i] != (uint8_t)(s->bytes + i)) s->bad_pattern = 1;
        } else if (s->q.len <= sizeof(s->payload)) {
            __builtin_memcpy(s->payload + s->bytes, s->block, n);
        }
        s->bytes += n;
        if (s->bytes < s->q.len) return 0;
    }
    s->header = 0;
    s->padding = (NX_HOT_HEADER + s->q.len) % 64 == 0;
    return hot_dispatch(s, ready, ack);
}
