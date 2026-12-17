/* SPDX-License-Identifier: MIT */
#ifndef NX769J_CDC_WATCHDOG_H
#define NX769J_CDC_WATCHDOG_H
#include <stdint.h>

/* This is a host lease, not a count of successful calls to dwc3_poll().
 * One poll owner parses lines. The independent timer never touches USB. */
#define NX_WD_BOOT_SECONDS 45u
#define NX_WD_FEED_SECONDS 15u
#define NX_WD_TX_SECONDS 3u
#define NX_WD_EXPIRED UINT64_MAX
#define NX_WD_PREFIX "NX769J WD FEED "
#define NX_WD_TOKEN 8u
#define NX_WD_TRIP UINT32_MAX

/* CPU1 owns the deadline. Only a new XNU sample may renew it. */
static inline int nx_wd_kernel_step(uint64_t *deadline, uint32_t *seen, uint32_t beat,
                                    uint64_t now, uint64_t hz, int fault)
{
    if (now >= *deadline || fault || !beat || beat == *seen) return 0;
    if (beat == NX_WD_TRIP) {
        *deadline = now;
        return 0;
    }
    *seen = beat;
    *deadline = now + NX_WD_FEED_SECONDS * hz;
    return 1;
}

struct nx_wd {
    uint64_t deadline;
    unsigned resetting;
};

struct nx_wd_line {
    unsigned used, discard;
    char token[NX_WD_TOKEN];
};

struct nx_tx_watch {
    uint64_t since, completed;
    unsigned pending;
};

static inline int nx_tx_stalled(struct nx_tx_watch *s, uint64_t now, uint64_t hz,
                                 unsigned pending, uint64_t completed)
{
    if (!pending || !s->pending || completed != s->completed) s->since = now;
    s->pending = pending;
    s->completed = completed;
    return pending && now - s->since >= NX_WD_TX_SECONDS * hz;
}

static inline void nx_wd_arm(struct nx_wd *w, uint64_t now, uint64_t hz)
{
    __atomic_store_n(&w->deadline, now + NX_WD_BOOT_SECONDS * hz, __ATOMIC_RELEASE);
}

static inline int nx_wd_enabled(const struct nx_wd *w)
{
    return __atomic_load_n(&w->deadline, __ATOMIC_ACQUIRE) != 0;
}

/* A late feed cannot revive a timed-out boot, including across a USB reset. */
static inline int nx_wd_feed(struct nx_wd *w, uint64_t now, uint64_t hz)
{
    uint64_t limit = __atomic_load_n(&w->deadline, __ATOMIC_ACQUIRE);
    if (!limit || limit == NX_WD_EXPIRED || now >= limit) return 0;
    return __atomic_compare_exchange_n(&w->deadline, &limit, now + NX_WD_FEED_SECONDS * hz,
                                        0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
}

static inline int nx_wd_expired(struct nx_wd *w, uint64_t now)
{
    uint64_t limit = __atomic_load_n(&w->deadline, __ATOMIC_ACQUIRE);
    if (limit == NX_WD_EXPIRED) return 1;
    if (!limit || now < limit) return 0;
    return __atomic_compare_exchange_n(&w->deadline, &limit, NX_WD_EXPIRED,
                                        0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
}

static inline int nx_wd_claim(struct nx_wd *w)
{
    return !__atomic_exchange_n(&w->resetting, 1, __ATOMIC_ACQ_REL);
}

static inline void nx_wd_release(struct nx_wd *w)
{
    __atomic_store_n(&w->resetting, 0, __ATOMIC_RELEASE);
}

/* Exact LF-terminated line. Never treat other traffic as a heartbeat. */
static inline int nx_wd_byte(struct nx_wd_line *s, uint8_t byte)
{
    const unsigned prefix = sizeof(NX_WD_PREFIX) - 1;
    if (byte == '\n') {
        int valid = !s->discard && s->used == prefix + NX_WD_TOKEN;
        s->used = s->discard = 0;
        return valid;
    }
    if (s->discard) return 0;
    if (s->used < prefix) {
        if (byte != NX_WD_PREFIX[s->used]) s->discard = 1;
    } else if (s->used >= prefix + NX_WD_TOKEN ||
               !((byte >= '0' && byte <= '9') || (byte >= 'a' && byte <= 'f'))) {
        s->discard = 1;
    } else {
        s->token[s->used - prefix] = (char)byte;
    }
    ++s->used;
    return 0;
}
#endif
