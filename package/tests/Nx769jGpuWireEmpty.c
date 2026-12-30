// SPDX-License-Identifier: BSD-2-Clause-Patent
// Standalone host model. scripts/test_nx769j_gpu_wire_empty.py supplies
// unmodified XNU fragments in a temporary directory.
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define XNU_KERNEL_PRIVATE 1
#define CONFIG_SECLUDED_MEMORY 0
#define HAS_MTE 0
#define UPL_DEBUG 0
typedef uint32_t ppnum_t;
#include "types.inc"

enum {
    PAGE_SIZE = 4096, PAGES = MAX_UPL_SIZE_BYTES / PAGE_SIZE,
    OBJECT_SIZE = 82 << 20, SLOTS = OBJECT_SIZE / PAGE_SIZE,
    TAG = 42, INITIAL_WAIT = 7, INITIAL_WIRE = 13, INITIAL_INTERNAL = 17,
    KERN_SUCCESS = 0, KERN_MEMORY_ERROR = 10, VMPI_BATCH_PMAP_OP = 4,
    VM_PAGE_NOT_ON_Q = 0, VM_PAGE_IS_IOPL_WIRED = 1,
    VM_PAGE_GRAB_OPTIONS_NONE = 0, DW_clear_busy = 1
};
_Static_assert(MAX_UPL_SIZE_BYTES == (64U << 20) && PAGES == 16384 && SLOTS == 20992,
               "requires the stock 64 MiB UPL and a 4 KiB page");
#define PAGE_SIZE_64 UINT64_C(4096)
#define TRUE 1
#define FALSE 0
#define VM_PAGE_NULL NULL
#define VM_OBJECT_NULL NULL
#define VM_DEBUG_EVENT(...) ((void)0)
#define VM_PAGE_GET_PHYS_PAGE(p) ((p)->ppn)
#define SET_PAGE_DIRTY(p, arg) do { assert(!(arg)); (p)->vmp_dirty = true; } while (0)
#define HAS_DEFAULT_CACHEABILITY(a) (in_request(), ++s.cache_checks, (a) == VM_WIMG_USE_DEFAULT)
#define PMAP_BATCH_SET_CACHE_ATTR(o,list,attr,n,batch_op) do { (void)(n); (void)(batch_op); abort(); } while (0)
#define vm_object_iopl_wire_full(...) (abort(), FALSE)
#define panic(...) abort()
#define vm_object_pmap_protect(...) abort()
#define vm_page_unwire(...) abort()
#define vm_page_wakeup(...) abort()
#define counter_inc(...) abort()
typedef int boolean_t, kern_return_t, vm_tag_t, vm_grab_options_t;
typedef uint64_t vm_object_offset_t, upl_control_flags_t;
typedef struct upl_page_info *upl_page_info_array_t;
typedef struct page {
    ppnum_t ppn;
    int vmp_wire_count, vmp_q_state;
    bool vmp_absent, vmp_busy, vmp_dirty, vmp_reference;
} *vm_page_t;
typedef struct object {
    uint64_t vo_size;
    unsigned purgable, internal, all_reusable, wimg_bits;
    void *pager, *vo_copy, *shadow;
    bool blocked_access;
    unsigned resident_page_count, wired_page_count;
    vm_page_t at[SLOTS];
} *vm_object_t;
typedef struct upl {
    unsigned flags, highest_page;
    uint64_t lite_list[PAGES/64 + 1];
} *upl_t;
struct vm_page_delayed_work { vm_page_t dw_m; int dw_mask; };

static struct object obj;
static struct upl batch;
static struct page pages[PAGES];
static unsigned char bytes[SLOTS][PAGE_SIZE];
static struct upl_page_info info[PAGES + 2];
static int vm_page_wire_count, vm_upl_wait_for_pages, vm_page_internal_count, vm_page_external_count;
static struct { int reusable_count; } vm_page_stats_reusable;
static struct {
    int fail_at, failures, wait_mode;
    bool interrupt, locked, queue, preempt_off, floor, pl_req, activity, destroyed;
    int grabbed, waits, atomic_ops, wakeups, inserted, zeroed, marked, spin, freed;
    int credits, tracked, delayed_finish, collapses, locks, unlocks, cache_checks;
    uint64_t *dst_offset;
} s;

static void vm_object_lock_assert_exclusive(vm_object_t o) {
    assert(o == &obj && s.locked);
}
static void vm_object_lock(vm_object_t o) {
    assert(o == &obj && !s.locked && !s.queue);
    s.locked = true;
    ++s.locks;
}
static void vm_object_unlock(vm_object_t o) {
    vm_object_lock_assert_exclusive(o);
    assert(!s.queue && !s.preempt_off);
    s.locked = false;
    ++s.unlocks;
}
static int thread_priority_floor_start(void) {
    assert(s.locked && !s.floor);
    s.floor = true;
    return 73;
}
static void thread_priority_floor_end(int *token) {
    assert(*token == 73 && s.floor && !s.pl_req && !s.locked);
    s.floor = false;
}
static void vm_object_pl_req_begin(vm_object_t o) {
    vm_object_lock_assert_exclusive(o);
    assert(s.floor && !s.pl_req);
    s.pl_req = true;
}
static void vm_object_pl_req_end(vm_object_t o) {
    vm_object_lock_assert_exclusive(o);
    assert(s.pl_req && s.floor && s.tracked && s.delayed_finish);
    s.pl_req = false;
}
static void vm_object_activity_begin(vm_object_t o) {
    vm_object_lock_assert_exclusive(o);
    assert(!s.activity && s.pl_req);
    s.activity = true;
}
static void vm_object_activity_end(vm_object_t o) {
    vm_object_lock_assert_exclusive(o);
    assert(s.activity && s.pl_req && s.freed == s.inserted);
    s.activity = false;
}
static void vm_object_collapse(vm_object_t o, int offset, bool can_bypass) {
    vm_object_lock_assert_exclusive(o);
    assert(!s.activity && !offset && can_bypass && !o->resident_page_count);
    ++s.collapses;
}

static void in_request(void) {
    assert(s.locked && s.activity && s.pl_req && s.floor && !s.unlocks);
}
static void vm_page_lock_queues(void) {
    in_request();
    assert(!s.queue);
    s.queue = true;
}
static void vm_page_lockspin_queues(void) {
    vm_page_lock_queues();
    assert(++s.spin == 1 && s.inserted && vm_page_wire_count == INITIAL_WIRE);
}
static void vm_page_unlock_queues(void) {
    assert(s.queue && vm_page_wire_count == INITIAL_WIRE + s.inserted - s.freed);
    s.queue = false;
}

static void OSAddAtomic(int delta, int *counter) {
    in_request();
    assert(!s.queue && counter == &vm_upl_wait_for_pages);
    int remaining = PAGES - 1 - s.grabbed;
    assert(delta == ((s.atomic_ops & 1) ? -remaining : remaining));
    ++s.atomic_ops;
    *counter += delta;
}
static bool vm_page_wait(int interruptible) {
    in_request();
    assert(!s.queue && interruptible == s.wait_mode && s.grabbed == s.fail_at);
    assert(vm_upl_wait_for_pages == INITIAL_WAIT + PAGES - 1 - s.grabbed);
    assert(s.inserted == s.grabbed && s.marked == s.zeroed && s.zeroed == s.grabbed);
    assert(vm_page_wire_count == INITIAL_WIRE && vm_page_internal_count == INITIAL_INTERNAL);
    assert(*s.dst_offset == s.grabbed * PAGE_SIZE_64);
    ++s.waits;
    return !s.interrupt || s.waits < s.failures;
}
static ppnum_t physical(int n) {
    // Deliberately out of order, unique and above 4 GiB.
    return 0x140000u + ((unsigned)n * 12289u % PAGES);
}
static vm_page_t vm_page_grab_options(vm_grab_options_t options) {
    in_request();
    assert(!s.queue && !options && s.grabbed < PAGES && s.marked == s.grabbed);
    assert(vm_upl_wait_for_pages == INITIAL_WAIT);
    if (s.grabbed == s.fail_at && s.waits < s.failures) return VM_PAGE_NULL;
    vm_page_t p = &pages[s.grabbed];
    *p = (struct page){.ppn = physical(s.grabbed), .vmp_busy = true};
    ++s.grabbed;
    return p;
}
static void vm_page_wakeup_done(vm_object_t o, vm_page_t p) {
    in_request();
    assert(o == &obj && p == &pages[s.wakeups] && p->vmp_busy && !p->vmp_absent);
    assert(p->vmp_reference && p->vmp_dirty && p->vmp_wire_count == 1);
    assert(p->vmp_q_state == VM_PAGE_IS_IOPL_WIRED && s.wakeups == s.inserted);
    p->vmp_busy = false;
    ++s.wakeups;
}
static void vm_page_insert_internal(vm_page_t p, vm_object_t o, uint64_t at, int tag,
                                    unsigned flags, struct vmpi_acct *acct) {
    in_request();
    assert(o == &obj && tag == TAG && flags == VMPI_BATCH_PMAP_OP && acct);
    assert(s.wakeups == s.inserted + 1 && p == &pages[s.inserted] && !p->vmp_busy);
    assert(at == s.inserted * PAGE_SIZE_64 && at < MAX_UPL_SIZE_BYTES && !o->at[s.inserted]);
    assert(acct->vmpi_inserted == (unsigned)s.inserted && !acct->vmpi_volatile && !acct->vmpi_external_wired);
    o->at[s.inserted++] = p;
    ++o->resident_page_count;
    ++o->wired_page_count;
    ++acct->vmpi_inserted;
    ++acct->vmpi_nonvolatile;
}
static void vm_page_zero_fill(vm_page_t p) {
    in_request();
    assert(s.zeroed + 1 == s.inserted && p == obj.at[s.zeroed] && !s.queue);
    memset(bytes[s.zeroed++], 0, PAGE_SIZE);
}
static void bitmap_set(uint64_t *bits, int i) {
    in_request();
    assert(bits == batch.lite_list && i == s.marked && i < PAGES && s.zeroed == i + 1);
    assert(!(bits[i/64] & (UINT64_C(1) << (i%64))));
    bits[i/64] |= UINT64_C(1) << (i%64);
    ++s.marked;
}

typedef int ledger_t;
typedef struct { int vmo_nonvolatile, vmo_footprint, vmo_volatile, vmo_external_wired; } vmo_ledgers_t;
#define VM_OBJECT_LEDGER(o) ((o) == &obj)
#define vm_object_ledger_tag_ledgers(o) ((vmo_ledgers_t){1, 2, 3, 4})
#define ptoa(n) ((n) * PAGE_SIZE_64)
#define os_atomic_add(ptr,n,order) (*(ptr) += (n))
static void disable_preemption(void) {
    in_request();
    assert(!s.queue && !s.preempt_off && s.spin == 1);
    s.preempt_off = true;
}
static void enable_preemption(void) {
    assert(s.preempt_off && s.credits == 2);
    s.preempt_off = false;
}
static void counter_add_preemption_disabled(int *counter, unsigned n) {
    assert(s.preempt_off && n == (unsigned)s.inserted && counter == &vm_page_internal_count);
    *counter += (int)n;
}
static void ledger_credit_nopreempt(ledger_t l, int index, uint64_t n) {
    assert(l && s.preempt_off && index == ++s.credits && n == s.inserted * PAGE_SIZE_64);
}
static vm_page_t vm_page_lookup(vm_object_t o, uint64_t off) {
    in_request();
    assert(o == &obj && !s.queue && s.interrupt && off == s.freed * PAGE_SIZE_64);
    assert(s.freed < s.inserted && *s.dst_offset == s.inserted * PAGE_SIZE_64);
    return o->at[s.freed];
}
static void vm_page_free(vm_page_t p) {
    in_request();
    assert(s.queue && p == obj.at[s.freed] && p->vmp_wire_count == 1 && s.credits == 2);
    assert(vm_page_internal_count == INITIAL_INTERNAL + s.inserted - s.freed);
    assert(!p->vmp_busy && !p->vmp_absent && p->vmp_q_state == VM_PAGE_IS_IOPL_WIRED);
    p->vmp_wire_count = 0;
    p->vmp_q_state = VM_PAGE_NOT_ON_Q;
    obj.at[s.freed++] = NULL;
    --obj.wired_page_count;
    --obj.resident_page_count;
    --vm_page_internal_count;
    --vm_page_wire_count;
}
static void upl_destroy(upl_t upl) {
    assert(!s.locked && !s.queue && upl == &batch && s.collapses == 1 && !s.destroyed);
    s.destroyed = true; // Retain the final bitmap for inspection in the fixture.
}
static void _vm_track_iopl_request(int n, int tag, int status) {
    assert(!s.locked && !s.queue && s.pl_req && s.floor && ++s.tracked == 1);
    assert(status == (s.interrupt ? MACH_SEND_INTERRUPTED : KERN_SUCCESS));
    assert(s.destroyed == s.interrupt && n == s.inserted && tag == TAG);
    assert(*s.dst_offset == s.inserted * PAGE_SIZE_64);
}
static void vm_page_delayed_work_finish_ctx(struct vm_page_delayed_work *p) {
    assert(p && !p->dw_m && !p->dw_mask && s.tracked && ++s.delayed_finish == 1);
}

#include "helpers.inc"

// Supply the already selected branch and the original caller's initial
// locals. The include contains the stock lock acquisition, call, finish
// and return_err paths. Any fallthrough into the slow path aborts.
static kern_return_t selected(upl_t *upl_ptr, unsigned *page_list_count,
                              upl_control_flags_t cntrl_flags) {
    vm_object_t object = &obj;
    upl_t upl = &batch;
    upl_page_info_array_t user_page_list = &info[1];
    const unsigned size = MAX_UPL_SIZE_BYTES, size_in_pages = size / PAGE_SIZE;
    vm_object_offset_t offset = 0, dst_offset = 0;
    unsigned entry __attribute__((unused)), xfer_size __attribute__((unused));
    vm_page_t dst_page;
    vm_tag_t tag = TAG;
    int ret, page_grab_count = -1, dw_index, dw_count = 0, token = 0;
    struct vm_page_delayed_work ctx = {0}, *dwp_start = &ctx, *dwp __attribute__((unused));
    bool dwp_finish_ctx = true, need_pl_req_end = false, free_wired_pages = false;
    bool fast_path_full_req = false, fast_path_empty_req = true, set_cache_attr_needed = true;
    s.dst_offset = &dst_offset;
#include "selected.inc"

static void trial(int fail_at, int failures, bool interrupt) {
    s = (typeof(s)){.fail_at = fail_at, .failures = failures, .interrupt = interrupt,
                    .wait_mode = interrupt ? THREAD_ABORTSAFE : THREAD_UNINT};
    obj = (struct object){.internal = 1, .purgable = VM_PURGABLE_DENY,
                          .wimg_bits = VM_WIMG_USE_DEFAULT, .vo_size = OBJECT_SIZE};
    vm_page_internal_count = INITIAL_INTERNAL;
    vm_page_wire_count = INITIAL_WIRE;
    vm_upl_wait_for_pages = INITIAL_WAIT;
    memset(bytes, 0xa5, sizeof(bytes));
    memset(pages, 0, sizeof(pages));
    memset(info, 0xff, sizeof(info));
    memset(&batch, 0, sizeof(batch));
    batch.lite_list[PAGES/64] = UINT64_MAX;
    upl_t result = NULL;
    unsigned count = PAGES;
    upl_control_flags_t flags = UPL_SET_IO_WIRE | UPL_SET_LITE;
    // The board gate accepts the uninterruptible flags only. Inject the
    // interruptible variant solely to exercise XNU's stock failure path.
    if (interrupt) flags |= UPL_SET_INTERRUPTIBLE;
    int rc = selected(&result, &count, flags);
    s.dst_offset = NULL;
    const int done = interrupt ? fail_at : PAGES;
    const int retained = interrupt ? 0 : PAGES;
    assert(rc == (interrupt ? MACH_SEND_INTERRUPTED : KERN_SUCCESS));
    assert(result == (interrupt ? NULL : &batch) && count == PAGES);
    assert(s.waits == failures && s.atomic_ops == failures * 2 && vm_upl_wait_for_pages == INITIAL_WAIT);
    assert(!s.locked && !s.queue && !s.preempt_off && !s.floor && !s.pl_req);
    assert(s.locks == 2 && s.unlocks == 2 && s.activity == !interrupt && s.destroyed == interrupt);
    assert(s.collapses == interrupt && s.tracked == 1 && s.delayed_finish == 1);
    assert(s.cache_checks == !interrupt);
    assert(s.grabbed == done && s.inserted == done && s.zeroed == done && s.marked == done);
    assert(s.wakeups == done && s.freed == done - retained && s.spin == !!done);
    assert(s.credits == (done ? 2 : 0) && !vm_page_external_count && !vm_page_stats_reusable.reusable_count);
    assert(vm_page_wire_count == INITIAL_WIRE + retained && vm_page_internal_count == INITIAL_INTERNAL + retained);
    assert(obj.resident_page_count == (unsigned)retained && obj.wired_page_count == (unsigned)retained);
    assert(obj.vo_size == OBJECT_SIZE && batch.lite_list[PAGES/64] == UINT64_MAX);

    unsigned char zero[PAGE_SIZE] = {0}, poison[PAGE_SIZE];
    memset(poison, 0xa5, sizeof(poison));
    ppnum_t high = 0;
    for (int i = 0; i < SLOTS; ++i) {
        assert(!memcmp(bytes[i], i < done ? zero : poison, PAGE_SIZE));
        assert(obj.at[i] == (i < retained ? &pages[i] : NULL));
        if (i >= PAGES) continue;
        assert(pages[i].vmp_wire_count == (i < retained));
        assert(((batch.lite_list[i/64] >> (i%64)) & 1) == (i < done));
        if (i >= done) continue;
        const struct upl_page_info *v = &info[1+i];
        assert(v->phys_addr == physical(i) && v->dirty && !v->absent && !v->device &&
               !v->free_when_done && !v->precious && !v->speculative && !v->cs_validated &&
               !v->cs_tainted && !v->cs_nx && !v->needed && !v->mark);
        if (v->phys_addr > high) high = v->phys_addr;
    }
    assert(batch.highest_page == high);
    for (int i = 0; i < PAGES + 2; ++i) {
        if (i >= 1 && i <= done) continue;
        struct upl_page_info untouched;
        memset(&untouched, 0xff, sizeof(untouched));
        // vm_object_iopl_request clears list[0].device before the first grab.
        if (i == 1) untouched.device = 0;
        assert(!memcmp(&info[i], &untouched, sizeof(untouched)));
    }
}

int main(void) {
    trial(-1, 0, false);
    const int positions[] = {0, PAGES/2, PAGES-1};
    for (unsigned i = 0; i < sizeof(positions)/sizeof(positions[0]); ++i) {
        trial(positions[i], 1, false);
        trial(positions[i], 2, false);
        trial(positions[i], 1, true);
        trial(positions[i], 2, true);
    }
    puts("PASS XNU wire_empty: 13 cases, 16384 pages, untouched 18 MiB tail");
}
