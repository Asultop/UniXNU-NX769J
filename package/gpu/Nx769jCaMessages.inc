// SPDX-License-Identifier: BSD-2-Clause-Patent
// Optional 24A446 timing sampler for mach_msg.c. The comparison is a
// diagnostic label only. No task, port, request body or user pointer is held.
#ifndef NX_CA_TEST
#include <kern/clock.h>
// Match bsd/kern/kern_proc.c. Only inspect the current task's live process.
extern const char *proc_name_address(void *);
extern uint32_t nx769j_ui_trace_active(void);
extern bool nx769j_is_current_presenter(void);
#endif

// The qualified 24A446 clock runs at 19.2 MHz. All IPC timestamps are
// relative to a monotonically increasing GPU window start in Mach ticks.
enum {
    NX_CA_WIDTH = 76800u,
    NX_CA_BINS = 256u,
    NX_CA_LIMIT = NX_CA_WIDTH * NX_CA_BINS,
    NX_CA_COUNT = 65535u
};
struct nx_ca_span {
    uint64_t token;
    uint32_t delta, high;
};
struct nx_ca_histogram {
    uint32_t starts[NX_CA_BINS], ends[NX_CA_BINS];
    uint32_t first, last, peak;
    uint64_t ticks;
};
struct nx_ca_bank {
    uint64_t token, last_opened, owner[2];
    uint32_t gesture, writers, pending;
    uint32_t counts[2], failed[2];
    struct nx_ca_histogram group[4];
};
_Static_assert(sizeof(struct nx_ca_bank) < 8704, "Bounded 24A446 bank");
_Static_assert(__atomic_always_lock_free(4, 0) && __atomic_always_lock_free(8, 0), "Atomic counters required");
static struct nx_ca_bank nx_ca;

// These are serialized by the sole GPU reporting worker.
void nx769j_ca_open(uint64_t, uint32_t);
void nx769j_ca_close(uint64_t, uint32_t, uint64_t);

void
nx769j_ca_open(uint64_t token, uint32_t gesture)
{
    if (!gesture || gesture != nx769j_ui_trace_active() || token <= nx_ca.last_opened ||
        __atomic_load_n(&nx_ca.token, __ATOMIC_SEQ_CST) ||
        __atomic_load_n(&nx_ca.writers, __ATOMIC_SEQ_CST)) {
        return;
    }
    nx_ca.last_opened = token;
    nx_ca.gesture = gesture;
    nx_ca.owner[0] = nx_ca.owner[1] = 0;
    nx_ca.pending = 0;
    __builtin_memset(nx_ca.group, 0, sizeof(nx_ca.group));
    for (unsigned i = 0; i < 4; ++i) nx_ca.group[i].first = UINT32_MAX;
    nx_ca.counts[0] = nx_ca.counts[1] = 0;
    nx_ca.failed[0] = nx_ca.failed[1] = 0;
    __atomic_store_n(&nx_ca.token, token, __ATOMIC_SEQ_CST);
}

// Protect only the nonblocking writes. A delayed entrant rechecks the
// monotonically increasing token before touching any reused bank fields.
static inline bool
nx_ca_enter(uint64_t token)
{
    __atomic_fetch_add(&nx_ca.writers, 1u, __ATOMIC_SEQ_CST);
    if (token == __atomic_load_n(&nx_ca.token, __ATOMIC_SEQ_CST)) {
        return true;
    }
    __atomic_fetch_sub(&nx_ca.writers, 1u, __ATOMIC_SEQ_CST);
    return false;
}

static inline void
nx_ca_leave(void)
{
    __atomic_fetch_sub(&nx_ca.writers, 1u, __ATOMIC_SEQ_CST);
}

// The four send forms share this header ID range in 24A446 QuartzCore.
// Include only a matching local role. A send and a receive are independent
// samples and must never be paired by order, ID or nearest timestamp.
static inline struct nx_ca_span
nx_ca_begin(mach_msg_id_t id, unsigned receive)
{
    const struct nx_ca_span none = {0, 0, 0};
    if (id < 40002 || id > 40005 || receive > 1) {
        return none;
    }
    uint64_t token = __atomic_load_n(&nx_ca.token, __ATOMIC_SEQ_CST);
    if (!token) {
        return none;
    }
    void *p = get_bsdtask_info(current_task());
    if (!p) {
        return none;
    }
    const char *name = proc_name_address(p);
    if (!name || (receive ? strncmp(name, "backboardd", sizeof("backboardd")) ||
                  !nx769j_is_current_presenter() : strncmp(name, "SpringBoard", sizeof("SpringBoard")))) {
        return none;
    }
    const uint64_t identity = get_task_uniqueid(current_task());
    const uint32_t gesture = nx769j_ui_trace_active();
    if (!nx_ca_enter(token)) {
        return none;
    }
    uint64_t prior = 0;
    if (!identity || identity == UINT64_MAX || gesture != nx_ca.gesture ||
        (!__atomic_compare_exchange_n(&nx_ca.owner[receive], &prior, identity, false,
            __ATOMIC_RELAXED, __ATOMIC_RELAXED) && prior != identity)) {
        __atomic_fetch_add(&nx_ca.failed[receive], 1u, __ATOMIC_RELAXED);
        nx_ca_leave();
        return none;
    }
    // A blocked or abandoned operation invalidates only this window.
    // No writer reservation crosses ipc_kmsg_send or a copyout.
    __atomic_fetch_add(&nx_ca.pending, 1u, __ATOMIC_RELAXED);
    nx_ca_leave();
    uint64_t now = mach_absolute_time();
    uint32_t delta = (now >= token && now - token < NX_CA_LIMIT) ?
        (uint32_t)(now - token) : UINT32_MAX;
    return (struct nx_ca_span){token, delta, id >= 40004};
}

static inline void
nx_ca_end(struct nx_ca_span span, unsigned receive, mach_msg_return_t status)
{
    if (!span.token || receive > 1 ||
        span.token != __atomic_load_n(&nx_ca.token, __ATOMIC_SEQ_CST)) {
        return;
    }
    const uint64_t now = mach_absolute_time();
    const uint32_t gesture = nx769j_ui_trace_active();
    if (!nx_ca_enter(span.token)) return;
    if (status != MACH_MSG_SUCCESS || gesture != nx_ca.gesture || span.high > 1 ||
        now < span.token || now - span.token >= NX_CA_LIMIT || span.delta > now - span.token) {
        __atomic_fetch_add(&nx_ca.failed[receive], 1u, __ATOMIC_RELAXED);
    } else if (__atomic_fetch_add(&nx_ca.counts[receive], 1u, __ATOMIC_RELAXED) >= NX_CA_COUNT) {
        __atomic_fetch_add(&nx_ca.failed[receive], 1u, __ATOMIC_RELAXED);
    } else {
        const uint32_t done = (uint32_t)(now - span.token);
        const uint32_t elapsed = done - span.delta;
        struct nx_ca_histogram *g = &nx_ca.group[2 * receive + span.high];
        __atomic_fetch_add(&g->starts[span.delta / NX_CA_WIDTH], 1u, __ATOMIC_RELAXED);
        __atomic_fetch_add(&g->ends[done / NX_CA_WIDTH], 1u, __ATOMIC_RELAXED);
        __atomic_fetch_add(&g->ticks, (uint64_t)elapsed, __ATOMIC_RELAXED);
        __atomic_fetch_min(&g->first, span.delta, __ATOMIC_RELAXED);
        __atomic_fetch_max(&g->last, done, __ATOMIC_RELAXED);
        __atomic_fetch_max(&g->peak, elapsed, __ATOMIC_RELAXED);
    }
    __atomic_fetch_sub(&nx_ca.pending, 1u, __ATOMIC_RELAXED);
    nx_ca_leave();
}

static unsigned long long
nx_ca_us(uint64_t ticks)
{
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(ticks, &ns);
    return ns / 1000;
}

struct nx_ca_mask {
    uint64_t start[4], end[4], touched[4];
    uint32_t count, burst;
};

// A closed interval [entry, completion] touches bin i if it intersects
// [i*width, (i+1)*width). A zero-duration event still has one occupied bin.
// A span ending exactly on a boundary touches the bin on the right.
static bool
nx_ca_reduce(const struct nx_ca_histogram *g, uint32_t duration, struct nx_ca_mask *m)
{
    uint32_t live = 0;
    for (unsigned i = 0; i < NX_CA_BINS; i++) {
        uint32_t a = g->starts[i], b = g->ends[i];
        if (!live && !a && !b) continue;
        if (i * NX_CA_WIDTH >= duration || a > NX_CA_COUNT - m->count) return false;
        m->count += a;
        if (a > m->burst) m->burst = a;
        live += a;
        if (live < b) return false;
        const uint64_t bit = 1ull << (i % 64);
        if (a) m->start[i / 64] |= bit;
        if (b) m->end[i / 64] |= bit;
        if (live) m->touched[i / 64] |= bit;
        live -= b;
    }
    if (live) return false;
    if (!m->count) return g->first == UINT32_MAX && !g->last && !g->peak && !g->ticks;
    return g->first <= g->last && g->last < duration &&
        g->peak <= g->last - g->first && g->ticks >= g->peak &&
        g->ticks <= (uint64_t)g->peak * m->count &&
        g->starts[g->first / NX_CA_WIDTH] && g->ends[g->last / NX_CA_WIDTH];
}

#define NX_CA_HEX "%016llx%016llx%016llx%016llx"
#define NX_CA_WORDS(v) (unsigned long long)(v)[3], (unsigned long long)(v)[2], \
    (unsigned long long)(v)[1], (unsigned long long)(v)[0]

// Only the serial GPU worker emits this summary. An invalid bank emits
// one diagnostic line and no masks, and the next gesture starts fresh.
void
nx769j_ca_close(uint64_t token, uint32_t gesture, uint64_t stop)
{
    uint64_t opened = __atomic_exchange_n(&nx_ca.token, 0, __ATOMIC_SEQ_CST);
    const unsigned long long us = nx_ca_us(token);
    if (!token || !opened || opened != token || !gesture || nx_ca.gesture != gesture ||
        gesture != nx769j_ui_trace_active() || stop <= opened ||
        __atomic_load_n(&nx_ca.writers, __ATOMIC_SEQ_CST) || nx_ca.pending) {
        printf("NX769J CAB id=%u us=%llu v=2 reject=1\n", gesture, us);
        return;
    }
    const uint64_t duration = stop - token;
    struct nx_ca_mask masks[4] = {0};
    bool ok = duration <= NX_CA_LIMIT && !nx_ca.failed[0] && !nx_ca.failed[1];
    for (unsigned i = 0; ok && i < 4; ++i)
        ok = nx_ca_reduce(&nx_ca.group[i], (uint32_t)duration, &masks[i]);
    for (unsigned d = 0; ok && d < 2; ++d)
        ok = nx_ca.counts[d] <= NX_CA_COUNT &&
            nx_ca.counts[d] == masks[d*2].count + masks[d*2+1].count;
    printf("NX769J CAB id=%u us=%llu v=2 stop=%llu ticks=%llu w=%u n=%u/%u failed=%u/%u valid=%u\n",
        gesture, us, nx_ca_us(stop), (unsigned long long)duration, NX_CA_WIDTH,
        nx_ca.counts[0], nx_ca.counts[1], nx_ca.failed[0], nx_ca.failed[1], (unsigned)ok);
    if (!ok) return;
    for (unsigned i = 0; i < 4; ++i) {
        const struct nx_ca_mask *m = &masks[i];
        const struct nx_ca_histogram *g = &nx_ca.group[i];
        printf("NX769J CAH id=%u us=%llu v=2 p=%u h=%u n=%u burst=%u t=%u/%u/%u/%llu "
               "a=" NX_CA_HEX " b=" NX_CA_HEX " o=" NX_CA_HEX "\n",
            gesture, us, i / 2u, i % 2u, m->count, m->burst,
            m->count ? g->first : 0, g->last, g->peak, (unsigned long long)g->ticks,
            NX_CA_WORDS(m->start), NX_CA_WORDS(m->end), NX_CA_WORDS(m->touched));
    }
}
#undef NX_CA_WORDS
#undef NX_CA_HEX
