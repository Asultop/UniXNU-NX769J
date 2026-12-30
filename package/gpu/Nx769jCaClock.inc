// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included by the private mk_timer.c. No ports or timer addresses leave the trap.
// The serialized display worker opens and closes one scripted window at a time.
#ifndef NXCD_HOST
#include <kern/clock.h>
#include <kern/task.h>
extern const char *proc_name_address(void *);
extern uint32_t nx769j_ui_trace_active(void);
extern bool nx769j_is_current_presenter(void);
#endif

enum {
    NXCD_STEP = 76800u, NXCD_LIMIT = NXCD_STEP * 256u, NXCD_MAX = 512u,
    NXCD_MS = 19200u
};
enum nxcd_result {
    NXCD_PENDING, NXCD_SENT, NXCD_BUSY, NXCD_ERROR, NXCD_CANCEL, NXCD_REPLACED,
    // A dispatch crossing close must never look like an overdue arm.
    NXCD_DISPATCHING
};
struct nxcd_caller {
    uint64_t token, uid;
    uint32_t id, role;
};
struct nxcd_arm {
    uint32_t arm, due, finish;
    uint8_t role, result;
};
struct nxcd_bank {
    uint64_t token, last, owner[2];
    uint32_t id, count, writers, invalid, base, active_at;
    struct nxcd_arm arms[NXCD_MAX];
};
static struct nxcd_bank nxcd;
_Static_assert(sizeof(nxcd) < 8704 && __atomic_always_lock_free(8, 0) &&
    __atomic_always_lock_free(4, 0), "Bounded clock bank with native atomics");

void nx769j_clock_open(uint64_t, uint32_t);
uint64_t nx769j_clock_stop(void);
void nx769j_clock_close(uint64_t, uint64_t, uint32_t, uint64_t, uint32_t, uint64_t, uint64_t);

static inline void
nxcd_leave(void)
{
    __atomic_fetch_sub(&nxcd.writers, 1u, __ATOMIC_SEQ_CST);
}

static inline bool
nxcd_enter(uint64_t token)
{
    __atomic_fetch_add(&nxcd.writers, 1u, __ATOMIC_SEQ_CST);
    if (token && __atomic_load_n(&nxcd.token, __ATOMIC_SEQ_CST) == token) return true;
    nxcd_leave();
    return false;
}

void
nx769j_clock_open(uint64_t token, uint32_t id)
{
    if (!id || token <= nxcd.last || id != nx769j_ui_trace_active() ||
        __atomic_load_n(&nxcd.token, __ATOMIC_SEQ_CST) ||
        __atomic_load_n(&nxcd.writers, __ATOMIC_SEQ_CST)) return;

    // Never recycle a 16-bit ticket. A stale timer cannot match a later window.
    // Only real slots consume tickets, and exhausted boots fail closed.
    const uint32_t used = nxcd.count > NXCD_MAX ? NXCD_MAX : nxcd.count;
    if (used >= UINT16_MAX - nxcd.base) return;
    nxcd.base += used;
    nxcd.last = token;
    nxcd.owner[0] = nxcd.owner[1] = 0;
    nxcd.id = id;
    nxcd.count = nxcd.invalid = 0;
    const uint64_t now = mach_absolute_time();
    if (now < token || now - token >= NXCD_LIMIT) return;
    nxcd.active_at = (uint32_t)(now - token);
    __atomic_store_n(&nxcd.token, token, __ATOMIC_SEQ_CST);
}

uint64_t
nx769j_clock_stop(void)
{
    return __atomic_exchange_n(&nxcd.token, 0, __ATOMIC_SEQ_CST);
}

// Read the current task before taking the port or timer lock. Timer flags
// and a process role are a filter only. They do not identify a CA call site.
static inline struct nxcd_caller
nxcd_who(uint64_t flags, uint64_t leeway)
{
    const struct nxcd_caller none = {0};
    if (flags != MK_TIMER_CRITICAL || leeway) return none;
    const uint64_t t = __atomic_load_n(&nxcd.token, __ATOMIC_SEQ_CST);
    if (!t) return none;
    void *p = get_bsdtask_info(current_task());
    const char *name = p ? proc_name_address(p) : NULL;
    if (!name) return none;
    unsigned role = 0;
    if (strncmp(name, "SpringBoard", sizeof("SpringBoard"))) {
        if (strncmp(name, "backboardd", sizeof("backboardd")) ||
            !nx769j_is_current_presenter()) return none;
        role = 1;
    }
    return (struct nxcd_caller){t, get_task_uniqueid(current_task()),
        nx769j_ui_trace_active(), role};
}

static inline void nxcd_invalid(void)
{
    __atomic_store_n(&nxcd.invalid, 1u, __ATOMIC_RELAXED);
}

// Called with the timer lock and an active reservation taken before sampling
// the arm time. The original absolute clock read is shared.
static inline uint16_t
nxcd_record(struct nxcd_caller c, uint64_t now, uint64_t due)
{
    uint16_t tag = 0;
    uint64_t owner = 0;
    uint64_t *slot = c.role ? &nxcd.owner[1] : &nxcd.owner[0];
    if (c.id != nxcd.id || !c.uid || c.uid == UINT64_MAX || c.role > 1 ||
        now < c.token || now - c.token >= NXCD_LIMIT ||
        (!__atomic_compare_exchange_n(slot, &owner, c.uid, false,
            __ATOMIC_RELAXED, __ATOMIC_RELAXED) && owner != c.uid)) {
        nxcd_invalid();
    } else if (!__atomic_load_n(&nxcd.invalid, __ATOMIC_RELAXED)) {
        unsigned i = __atomic_fetch_add(&nxcd.count, 1u, __ATOMIC_RELAXED);
        if (i >= NXCD_MAX || i >= UINT16_MAX - nxcd.base) {
            nxcd_invalid();
        } else {
            // Already-due requests use their arm time as the earliest opportunity.
            uint64_t first = (due > now ? due : now) - c.token;
            nxcd.arms[i] = (struct nxcd_arm){(uint32_t)(now - c.token),
                first < NXCD_LIMIT ? (uint32_t)first : NXCD_LIMIT, 0, (uint8_t)c.role, NXCD_PENDING};
            tag = (uint16_t)(nxcd.base + i + 1u);
        }
    }
    nxcd_leave();
    return tag;
}

// The timer lock transfers a single ticket to the callback. Never reserve
// the bank across a kernel send. A stale tag cannot own a current slot.
static inline bool
nxcd_transition(uint16_t tag, enum nxcd_result result, uint64_t at)
{
    if (!tag) return false;
    uint64_t t = __atomic_load_n(&nxcd.token, __ATOMIC_SEQ_CST);
    if (!t || !nxcd_enter(t)) return false;
    bool ok = false;
    if (tag > nxcd.base) {
        unsigned i = tag - nxcd.base - 1u;
        if (i < NXCD_MAX && i < __atomic_load_n(&nxcd.count, __ATOMIC_RELAXED)) {
            struct nxcd_arm *arm = &nxcd.arms[i];
            const bool sent = result >= NXCD_SENT && result <= NXCD_ERROR;
            if (result == NXCD_DISPATCHING && arm->result == NXCD_PENDING) {
                ok = true;
            } else if (result > NXCD_PENDING && result <= NXCD_REPLACED &&
                arm->result == (sent ? NXCD_DISPATCHING : NXCD_PENDING) &&
                at >= t && at - t < NXCD_LIMIT && arm->arm <= at - t) {
                arm->finish = (uint32_t)(at - t);
                ok = true;
            }
            if (ok) arm->result = (uint8_t)result;
        }
        if (!ok) nxcd_invalid();
    }
    nxcd_leave();
    return ok;
}

static inline void
nxcd_disarm(uint16_t *slot, enum nxcd_result result)
{
    if (*slot) {
        uint16_t tag = *slot;
        *slot = 0;
        nxcd_transition(tag, result, mach_absolute_time());
    }
}

struct nxcd_stats {
    uint64_t arms[4], due[4], fired[4], delayed[4];
    uint32_t n[6], immediate, overdue, early, late, peak, peak_at;
    uint32_t in_arm, in_due, in_fire, in_sent, in_delayed, before_begin, last_lag;
};

static inline void
nxcd_bit(uint64_t bits[4], uint32_t ticks)
{
    uint32_t i = ticks / NXCD_STEP;
    uint64_t bit = 1ull << (i % 64);
    switch (i / 64) {
    case 0: bits[0] |= bit; break;
    case 1: bits[1] |= bit; break;
    case 2: bits[2] |= bit; break;
    case 3: bits[3] |= bit; break;
    }
}

static bool
nxcd_reduce(struct nxcd_stats stats[2], uint32_t duration, uint32_t lo, uint32_t hi)
{
    for (unsigned i = 0; i < nxcd.count; i++) {
        const struct nxcd_arm *a = &nxcd.arms[i];
        if (a->role > 1 || a->arm < nxcd.active_at || a->arm >= duration ||
            a->due < a->arm || a->due > NXCD_LIMIT || a->result > NXCD_REPLACED ||
            (a->result && (a->finish >= duration || a->finish < a->arm))) return false;
        struct nxcd_stats *s = a->role ? &stats[1] : &stats[0];
        s->n[a->result]++;
        nxcd_bit(s->arms, a->arm);
        if (a->arm >= lo && a->arm < hi) s->in_arm++;
        if (a->arm == a->due) s->immediate++;
        if (a->result == NXCD_CANCEL || a->result == NXCD_REPLACED) continue;
        if (a->due < duration) {
            nxcd_bit(s->due, a->due);
            if (a->due >= lo && a->due < hi) s->in_due++;
        }
        if (a->result == NXCD_PENDING) {
            if (a->due < duration) s->overdue++;
            continue;
        }
        const uint32_t t = a->finish;
        nxcd_bit(s->fired, t);
        uint32_t lag = t > a->due ? t - a->due : 0;
        if (t < a->due) s->early++;
        if (lag > s->peak) { s->peak = lag; s->peak_at = t; }
        if (lag >= NXCD_MS) { nxcd_bit(s->delayed, t); s->late++; }
        if (t >= lo && t < hi) {
            s->in_fire++;
            if (a->result == NXCD_SENT) s->in_sent++;
            if (lag >= NXCD_MS) s->in_delayed++;
            if (!s->before_begin || hi - t < s->before_begin) {
                s->before_begin = hi - t;
                s->last_lag = lag;
            }
        }
    }
    return true;
}

#define NXCD_MASK "%016llx%016llx%016llx%016llx"
#define NXCD_WORDS(v) (unsigned long long)(v)[3],(unsigned long long)(v)[2], \
    (unsigned long long)(v)[1],(unsigned long long)(v)[0]

// Run on the reporting worker after both sampling gates are closed.
void
nx769j_clock_close(uint64_t opened, uint64_t token, uint32_t id, uint64_t stop,
    uint32_t swap, uint64_t begin, uint64_t gap)
{
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(token, &ns);
    const unsigned long long us = (unsigned long long)(ns / 1000u);
    if (!token || opened != token || token != nxcd.last || !id || id != nxcd.id ||
        id != nx769j_ui_trace_active() || stop <= token || stop - token > NXCD_LIMIT ||
        __atomic_load_n(&nxcd.writers, __ATOMIC_SEQ_CST) || nxcd.invalid ||
        nxcd.count > NXCD_MAX || nxcd.active_at >= stop - token) {
        printf("NX769J CDT id=%u us=%llu v=1 reject=1\n", id, us);
        return;
    }
    struct nxcd_stats s[2] = {0};
    uint32_t lo = 0, hi = 0, duration = (uint32_t)(stop - token);
    if (swap && gap && begin < stop && begin > token && begin - token >= gap &&
        begin - token - gap >= nxcd.active_at) {
        hi = (uint32_t)(begin - token);
        lo = hi - (uint32_t)gap;
    } else {
        swap = 0;
    }
    if (!nxcd_reduce(s, duration, lo, hi)) {
        printf("NX769J CDT id=%u us=%llu v=1 reject=1\n", id, us);
        return;
    }
    printf("NX769J CDT id=%u us=%llu v=1 ticks=%u start=%u n=%u swap=%u gap=%u/%u\n",
        id, us, duration, nxcd.active_at, nxcd.count, swap, lo, hi);
    for (unsigned p = 0; p < 2; p++) {
        const struct nxcd_stats *r = p ? &s[1] : &s[0];
        printf("NX769J CDE id=%u us=%llu v=1 p=%u n=%u/%u/%u/%u/%u/%u"
               " timing=%u/%u/%u/%u/%u/%u gap=%u/%u/%u/%u/%u/%u/%u\n",
            id, us, p, r->n[0],r->n[1],r->n[2],r->n[3],r->n[4],r->n[5],
            r->immediate,r->overdue,r->early,r->late,r->peak,r->peak_at,
            r->in_arm,r->in_due,r->in_fire,r->in_sent,r->in_delayed,r->before_begin,r->last_lag);
        printf("NX769J CDM id=%u us=%llu v=1 p=%u a=" NXCD_MASK " d=" NXCD_MASK
               " f=" NXCD_MASK " l=" NXCD_MASK "\n",
            id, us, p, NXCD_WORDS(r->arms),NXCD_WORDS(r->due),
            NXCD_WORDS(r->fired),NXCD_WORDS(r->delayed));
    }
}
#undef NXCD_MASK
#undef NXCD_WORDS
