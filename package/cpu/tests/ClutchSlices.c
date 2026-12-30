// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only pset, thread lifetime and IRQ register model. The test runner
// injects the actual board helpers at both include sites. Set
// NX769J_CLUTCH_XNU to include the pinned XNU candidate filter as well.
#include <assert.h>
#include <stdlib.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define MAX_PSETS 2
#define __improbable(x) (x)
#define NX_CLUTCH_TIMING 1
#define TRUE 1
#define FALSE 0
#define TH_MODE_TIMESHARE 1
#define MAXPRI_THROTTLE 2
#define TH_BUCKET_SHARE_FG 1
#define TH_BUCKET_SCHED_MAX 6
#define os_atomic_load(ptr, ord) (*(ptr))
#define qe_element(link, T, field) ((T *)((char *)(link) - offsetof(T, field)))
#define qe_foreach_element(el, head, field)                                                              \
    for (queue_t iter = (head)->next; iter != (head) && ((el) = qe_element(iter, typeof(*(el)), field)); \
         iter = iter->next)
#define qe_foreach_element_safe qe_foreach_element
typedef int boolean_t;
typedef unsigned spl_t, sched_bucket_t;
typedef struct queue_entry {
    struct queue_entry *next, *prev;
} queue_head_t, queue_chain_t, *queue_t, *queue_entry_t;
static void init(queue_t head) {
    head->prev = head->next = head;
}
static void tail(queue_t head, queue_t item) {
    item->prev = head->prev;
    item->next = head;
    head->prev->next = item;
    head->prev = item;
}
static void remove_item(queue_t item) {
    assert(item->prev->next == item && item->next->prev == item);
    item->prev->next = item->next;
    item->next->prev = item->prev;
    item->next = item->prev = NULL;
}
typedef struct thread {
    unsigned sched_stamp, sched_mode, sched_pri, base_pri;
    uint64_t last_made_runnable_time;
    queue_chain_t th_clutch_timeshare_link;
    unsigned queued, refs, seen, updates, added;
    bool continuous;
} *thread_t;
typedef struct sched_clutch_bucket {
    unsigned scb_bucket, scb_thr_count, updates;
    struct sched_clutch_bucket *scb_group;
    queue_chain_t scb_listlink;
    queue_head_t scb_thread_timeshare_queue;
} *sched_clutch_bucket_t;
typedef struct sched_update_scan_context {
    uint64_t earliest_bg_make_runnable_time, earliest_normal_make_runnable_time, sched_tick_last_abstime;
} *sched_update_scan_context_t;
struct runq {
    unsigned remaining;
};
typedef struct sched_clutch_root {
    struct processor_set *scr_pset;
    struct {
        struct runq scrb_bound_thread_runq;
    } scr_bound_buckets[6];
    queue_head_t scr_clutch_buckets;
} *sched_clutch_root_t;
typedef struct processor_set {
    unsigned sched_lock, pset_id;
    struct sched_clutch_root pset_clutch_root;
} *processor_set_t;
struct nx_clutch_measurement {
    uint64_t start, held, bound, scanned, unlocked;
};
static struct nx_clutch_measurement nx_clutch_active[8];
static struct {
    struct {
        struct {
            uint64_t start_mt;
        } int_timeout;
    } machine;
} maintenance;
#define current_thread() (&maintenance)
static unsigned cpu_number(void) {
    return 2;
}
static uint64_t ticks = 100, peak, scan_peak, cost = 3, groupcost = 9, total_seen, added, processed,
                allocs, frees;
static unsigned pset_lck_grp, held, masked, nested, contention, misses, fair, windows, drains, overflows;
static unsigned sched_tick = 2, cpu_throttle_enabled = 1, moving, rounds, bound_passes;
static struct processor_set set;
static void thread_reference(thread_t th) {
    assert(th->queued && !th->refs && !th->added);
    ++th->added;
    ++th->refs;
    ++added;
}
static void assert_thread_magic(thread_t th) {
    assert(th->queued && held && masked);
    ++th->seen;
    ++total_seen;
    ticks += cost;
}
static uint64_t ml_get_timebase(void) {
    return ticks;
}
static spl_t splsched(void) {
    assert(masked == nested && !held);
    masked = 1;
    maintenance.machine.int_timeout.start_mt = ticks;
    return !nested;
}
static void splx(spl_t s) {
    assert(!held && masked && s == !nested);
    masked = nested;
    ticks += 3;
}
static bool lck_ticket_lock_try(unsigned *lock, unsigned *grp) {
    assert(masked && !held && !nested && lock == &set.sched_lock && grp == &pset_lck_grp);
    if (contention) {
        --contention;
        ++misses;
        return false;
    }
    ticks += 9;
    held = 1;
    return true;
}
static void pset_lock(processor_set_t p) {
    assert(masked && !held && p == &set);
    held = 1;
    ++fair;
    ticks += 9;
}
static void delay(unsigned step) {
    assert(step == 1 && !held && !masked);
    ticks += 19;
}
static void mutate(void);
static void pset_unlock(processor_set_t p) {
    assert(masked && held && p == &set);
    if (moving)
        mutate();
    held = 0;
    ticks += 10;
    assert(++windows < 200000);
}
static unsigned sched_clutch_root_count(sched_clutch_root_t r) {
    return r->scr_clutch_buckets.next != &r->scr_clutch_buckets;
}
static void sched_clutch_bucket_group_timeshare_update(sched_clutch_bucket_t g, sched_clutch_bucket_t cb,
                                                       uint64_t stamp) {
    assert(held && masked && g == cb && cb->scb_thr_count && stamp == 123);
    ++g->updates;
    ticks += groupcost;
}
static void nx_clutch_record(struct nx_clutch_measurement *m, unsigned tries, unsigned bucket,
                             bool full) {
    assert(!held && masked == nested && tries <= 32 && bucket >= 1 && bucket < 6);
    uint64_t span = m->unlocked - (m->start ? m->start : m->held - 9);
    if (span > peak)
        peak = span;
    if (m->scanned - m->bound > scan_peak)
        scan_peak = m->scanned - m->bound;
    if (full)
        ++overflows;
}

#ifndef NX_TEST_CLUTCH_XNU
static thread_t thread_update_array[128];
static uint32_t thread_update_count;
static boolean_t runq_scan_thread(thread_t thread, sched_update_scan_context_t context) {
    assert_thread_magic(thread);
    if (thread->sched_mode == TH_MODE_TIMESHARE && thread->sched_stamp != sched_tick) {
        if (thread_update_count == 128)
            return true;
        thread_update_array[thread_update_count++] = thread;
        thread_reference(thread);
    }
    const bool background = cpu_throttle_enabled && thread->sched_pri <= MAXPRI_THROTTLE &&
                            thread->base_pri <= MAXPRI_THROTTLE;
    uint64_t *earliest = background ? &context->earliest_bg_make_runnable_time
                                    : &context->earliest_normal_make_runnable_time;
    if (thread->last_made_runnable_time < *earliest)
        *earliest = thread->last_made_runnable_time;
    return false;
}
static boolean_t sched_clutch_timeshare_scan(queue_t head, uint16_t n,
                                             sched_update_scan_context_t context) {
    thread_t thread;
    qe_foreach_element(thread, head, th_clutch_timeshare_link) {
        if (runq_scan_thread(thread, context))
            return true;
        --n;
    }
    assert(!n);
    return false;
}
#endif
#include "ClutchCursor.inc"

static void dispose(thread_t t) {
    assert(!t->queued && !t->refs);
    memset(t, 0xf8, sizeof(*t));
    free(t);
    ++frees;
}
static void thread_update_process_threads(void) {
    assert(!held && masked == nested);
    ++drains;
    for (unsigned i = 0; i < thread_update_count; ++i) {
        thread_t t = thread_update_array[i];
        assert(t->refs == 1 && t->sched_stamp != sched_tick && t->sched_mode == TH_MODE_TIMESHARE &&
               !t->updates);
        ++processed;
        ++t->updates;
        t->sched_stamp = sched_tick;
        --t->refs;
        if (!t->queued)
            dispose(t);
        thread_update_array[i] = NULL;
    }
    thread_update_count = 0;
}
static thread_t new_thread(unsigned stamp, unsigned mode, unsigned pri, uint64_t time) {
    thread_t t = calloc(1, sizeof(*t));
    assert(t);
    ++allocs;
    t->queued = 1;
    t->continuous = !held;
    t->sched_stamp = stamp;
    t->sched_mode = mode;
    t->sched_pri = t->base_pri = pri;
    t->last_made_runnable_time = time;
    return t;
}
static boolean_t runq_scan(struct runq *q, sched_update_scan_context_t context) {
    assert(held && masked);
    ++ticks;
    ++bound_passes;
    while (q->remaining) {
        thread_t t = new_thread(0, 1, 3, 300);
        bool full = runq_scan_thread(t, context);
        t->queued = 0;
        if (full) {
            dispose(t);
            return true;
        }
        --q->remaining;
    }
    return false;
}
static sched_clutch_bucket_t append_group(unsigned bucket, unsigned n, unsigned kind) {
    sched_clutch_bucket_t g = calloc(1, sizeof(*g));
    assert(g);
    g->scb_group = g;
    g->scb_bucket = bucket;
    g->scb_thr_count = n;
    init(&g->scb_thread_timeshare_queue);
    for (unsigned i = 0; i < n; i++) {
        thread_t t = new_thread(kind == 1 ? 2 : 1, kind == 2 ? 0 : 1, i % 2 ? 1 : 4, i + 1);
        tail(&g->scb_thread_timeshare_queue, &t->th_clutch_timeshare_link);
    }
    tail(&set.pset_clutch_root.scr_clutch_buckets, &g->scb_listlink);
    return g;
}
static void drop(sched_clutch_bucket_t g, thread_t t) {
    assert(held && t->queued);
    nx_clutch_unlink_thread(&set.pset_clutch_root, g, t);
    remove_item(&t->th_clutch_timeshare_link);
    t->queued = 0;
    if (!t->refs)
        dispose(t);
    if (!--g->scb_thr_count) {
        nx_clutch_unlink_group(&set.pset_clutch_root, g);
        remove_item(&g->scb_listlink);
        memset(g, 0xe7, sizeof(*g));
        free(g);
    }
}
static unsigned changes[8];
static void drop_group(queue_entry_t entry) {
    sched_clutch_bucket_t g = qe_element(entry, struct sched_clutch_bucket, scb_listlink);
    unsigned n = g->scb_thr_count;
    while (n--)
        drop(g, qe_element(g->scb_thread_timeshare_queue.next, struct thread, th_clutch_timeshare_link));
}
static void mutate(void) {
    struct nx_clutch_walk *p = nx_clutch_walk_for(&set.pset_clutch_root);
    if (!p->groups.first || rounds++ > 600)
        return;
    if (moving == 2) {
        if (rounds != 1)
            return;
        assert(thread_update_count && p->groups.first != p->groups.last);
        sched_clutch_bucket_t a = qe_element(p->groups.first, struct sched_clutch_bucket, scb_listlink);
        sched_clutch_bucket_t b = qe_element(p->groups.last, struct sched_clutch_bucket, scb_listlink);
        thread_t t = thread_update_array[0];
        assert(t->refs == 1 && a->scb_thr_count > 1);
        nx_clutch_unlink_thread(&set.pset_clutch_root, a, t);
        remove_item(&t->th_clutch_timeshare_link);
        --a->scb_thr_count;
        tail(&b->scb_thread_timeshare_queue, &t->th_clutch_timeshare_link);
        ++b->scb_thr_count;
        return;
    }
    if (moving == 3) {
        if (rounds != 1)
            return;
        // Move the entire group out of this pset. The same addresses
        // can be re-enqueued at the tail without reviving this snapshot.
        struct processor_set other = {.pset_id = 1};
        other.pset_clutch_root.scr_pset = &other;
        struct nx_clutch_walk *q = nx_clutch_walk_for(&other.pset_clutch_root);
        assert(q != p && !q->groups.first && !q->threads.first);
        sched_clutch_bucket_t g = qe_element(p->groups.first, struct sched_clutch_bucket, scb_listlink);
        assert(p->threads.first && g->scb_thr_count);
        queue_t h = &g->scb_thread_timeshare_queue;
        unsigned n = g->scb_thr_count;
        // EDGE drains through the same thread-removal hook.
        while (n--) {
            thread_t t = qe_element(h->next, struct thread, th_clutch_timeshare_link);
            nx_clutch_unlink_thread(&set.pset_clutch_root, g, t);
            remove_item(&t->th_clutch_timeshare_link);
            t->continuous = false;
            tail(h, &t->th_clutch_timeshare_link);
        }
        assert(!p->threads.first && !p->threads.last);
        nx_clutch_unlink_group(&set.pset_clutch_root, g);
        remove_item(&g->scb_listlink);
        assert(!p->groups.first && !p->groups.last);
        queue_t dst = &other.pset_clutch_root.scr_clutch_buckets;
        init(dst);
        tail(dst, &g->scb_listlink);
        nx_clutch_capture(&q->groups, dst);
        nx_clutch_unlink_group(&other.pset_clutch_root, g);
        remove_item(&g->scb_listlink);
        assert(!q->groups.first && !q->groups.last);
        tail(&set.pset_clutch_root.scr_clutch_buckets, &g->scb_listlink);
        return;
    }
    unsigned m = rand() % 8;
    sched_clutch_bucket_t g = qe_element(p->groups.first, struct sched_clutch_bucket, scb_listlink);
    unsigned bucket = g->scb_bucket;
    if (m < 3 && p->threads.first) {
        queue_entry_t link = m == 0   ? p->threads.first
                             : m == 1 ? p->threads.last
                                      : g->scb_thread_timeshare_queue.next;
        drop(g, qe_element(link, struct thread, th_clutch_timeshare_link));
        ++changes[m];
    } else if (m == 3 || m == 4) {
        drop_group(m == 3 ? p->groups.first : p->groups.last);
        ++changes[m];
    } else if (m == 5) {
        thread_t t = new_thread(1, 1, 3, 1);
        tail(&g->scb_thread_timeshare_queue, &t->th_clutch_timeshare_link);
        ++g->scb_thr_count;
        ++changes[m];
    } else if (m == 6) {
        append_group(bucket, 7, 0);
        ++changes[m];
    } else {
        // Immediate removal and reinsertion at the same addresses.
        queue_t head = &g->scb_thread_timeshare_queue;
        thread_t t = qe_element(head->next, struct thread, th_clutch_timeshare_link);
        nx_clutch_unlink_thread(&set.pset_clutch_root, g, t);
        remove_item(&t->th_clutch_timeshare_link);
        t->continuous = false;
        tail(head, &t->th_clutch_timeshare_link);
        ++changes[7];
    }
}

#include "ClutchScan.inc"
// Delete every possible subset of the saved span in every order.
// The already-consumed prefix and tail appends must never become pending.
static void check_span(unsigned mask) {
    queue_head_t head, items[7];
    struct nx_clutch_span span = {};
    init(&head);
    for (unsigned i = 0; i < 6; ++i)
        tail(&head, &items[i]);
    nx_clutch_capture(&span, &head);
    nx_clutch_skip(&span, &items[0]);
    tail(&head, &items[6]);
    unsigned live = 0x3e;
    for (unsigned i = 0; i < 5; ++i) {
        unsigned pick = mask % 5 + 1;
        mask /= 5;
        if (!(live & (1u << pick)))
            continue;
        nx_clutch_skip(&span, &items[pick]);
        remove_item(&items[pick]);
        live &= ~(1u << pick);
        tail(&head, &items[pick]);
        if (live) {
            assert(span.first == &items[__builtin_ctz(live)]);
            assert(span.last == &items[31 - __builtin_clz(live)]);
        } else {
            assert(!span.first && !span.last);
        }
    }
}
static void validate(bool dynamic) {
    struct nx_clutch_walk *p = nx_clutch_walk_for(&set.pset_clutch_root);
    assert(!p->groups.first && !p->groups.last && !p->threads.first && !p->threads.last);
    assert(!held && nested == masked && !thread_update_count && processed == added);
    assert(drains == 5 + overflows);
    queue_t h = &set.pset_clutch_root.scr_clutch_buckets;
    held = 1;
    while (h->next != h) {
        sched_clutch_bucket_t g = qe_element(h->next, struct sched_clutch_bucket, scb_listlink);
        // Every untouched member must progress, even while peers leave
        // and return. A replacement appended past the cutoff can wait.
        thread_t t;
        qe_foreach_element(t, &g->scb_thread_timeshare_queue, th_clutch_timeshare_link) {
            assert(!t->refs);
            if (!dynamic || t->continuous) {
                assert(g->updates && t->seen);
                assert(t->sched_mode != TH_MODE_TIMESHARE || t->sched_stamp == sched_tick);
            }
        }
        drop_group(h->next);
    }
    held = 0;
    assert(frees == allocs);
}
int main(int argc, char **argv) {
    assert(argc == 2 || argc == 3);
    int mode = atoi(argv[1]);
    if (mode == 10)
        for (unsigned i = 0; i < 3125; ++i)
            check_span(i);
    if (argc == 3)
        srand((unsigned)atoi(argv[2]));
    set.pset_id = 0;
    set.pset_clutch_root.scr_pset = &set;
    init(&set.pset_clutch_root.scr_clutch_buckets);
    struct sched_update_scan_context ctx = {UINT64_MAX, UINT64_MAX, 123};
    switch (mode) {
    // Same synthetic time as the R363 scan phase. This does not
    // establish the handset's actual queue depth or per-thread cost.
    case 0:
    case 1:
        append_group(1, 4304, 1);
        break;
    case 2:
        append_group(2, 4608, 0);
        break;
    case 3:
        for (unsigned i = 0; i < 4000; i++)
            append_group(4, 1, 2);
        break;
    case 4:
        cost = 111;
        groupcost = 450;
        for (unsigned i = 0; i < 20; i++)
            append_group(1 + i % 5, 421, i % 3);
        break;
    case 5:
        moving = 1;
        for (unsigned i = 0; i < 120; i++)
            append_group(1 + i % 5, 65 + i % 3, i % 3);
        break;
    case 6:
        set.pset_clutch_root.scr_bound_buckets[1].scrb_bound_thread_runq.remaining = 128;
        append_group(1, 130, 0);
        break;
    case 7:
        set.pset_clutch_root.scr_bound_buckets[3].scrb_bound_thread_runq.remaining = 256;
        break;
    case 8:
        contention = 10000;
        append_group(1, 64, 0);
        break;
    case 9:
        masked = nested = 1;
        append_group(4, 120, 0);
        break;
    case 10:
        break;
    // A single indivisible group update can exceed the soft budget.
    case 11:
        groupcost = 12921;
        append_group(1, 1, 2);
        break;
    case 12:
        moving = 2;
        append_group(1, 60, 0);
        append_group(1, 10, 0);
        break;
    case 13:
        moving = 3;
        append_group(1, 70, 0);
        break;
    default:
        abort();
    }
    if (mode == 0)
        nx_old_clutch_scan(&set, &ctx);
    else
        nx769j_clutch_scan(&set, &ctx);
    validate(moving);
    if (mode == 0)
        assert(peak == 12941 && scan_peak == 12921 && !added);
    if (mode == 1)
        assert(total_seen == 4304 && !added && peak < 150 && ctx.earliest_bg_make_runnable_time == 2 &&
               ctx.earliest_normal_make_runnable_time == 1);
    if (mode == 2)
        assert(added == 4608 && overflows == 35);
    if (mode == 3)
        assert(total_seen == 4000 && !added && overflows == 0);
    if (mode == 4)
        assert(scan_peak >= 3072 && scan_peak < 3600);
    if (mode == 5)
        for (unsigned i = 0; i < 8; i++)
            assert(changes[i]);
    if (mode == 6)
        assert(overflows == 2 && added == 258);
    if (mode == 7)
        assert(overflows == 1 && added == 256);
    if (mode == 8)
        assert(fair == windows && misses == 32 * fair);
    if (mode == 9)
        assert(fair == windows && !misses && nested == 1);
    if (mode == 10)
        assert(windows == 5 && !added && !total_seen);
    if (mode == 11)
        assert(scan_peak >= 12921);
    if (mode == 12)
        assert(added == 70 && processed == 70 && total_seen == 70);
    if (mode == 13)
        assert(added == 30 && processed == 30);
    printf("mode=%d windows=%u overflow=%u visits=%llu added=%llu scan_peak=%llu locked=%llu\n", mode,
           windows, overflows, (unsigned long long)total_seen, (unsigned long long)added,
           (unsigned long long)scan_peak, (unsigned long long)peak);
    return 0;
}
