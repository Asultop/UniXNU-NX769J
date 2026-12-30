// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included only by the resident DEVELOPMENT ticket lock. The observed
// pset lock serializes owners. Interrupts and preemption are unchanged.
struct nx_pset_record {
    uint64_t start;
    uintptr_t owner;
    uint32_t site;
    uint32_t ctid;
    uint64_t peak;
} __attribute__((aligned(128)));
static struct nx_pset_record nx_pset_cpu[8];
#if defined(NX769J_PSET_TRACE) && NX769J_PSET_TRACE == 1 && !CONFIG_PV_TICKET
static uint64_t nx_pset_deadline_handoffs;
#endif

static inline bool
nx_pset_target(lck_ticket_t *lock)
{
    return lock == &pset_for_id(0)->sched_lock;
}

static inline void
nx_pset_enter(lck_ticket_t *lock, uintptr_t pc)
{
    if (!nx_pset_target(lock)) return;
    const unsigned cpu = cpu_number();
    if (cpu >= 8) return;
    struct nx_pset_record *r = &nx_pset_cpu[cpu];
    // Use a link-relative BL offset. Never copy a remote stack or read
    // through a remote thread pointer. This image uses 4-byte instructions.
    uint32_t site = (uint32_t)((uint64_t)(uint32_t)pc + (1ull << 32) - 4 -
        (uint32_t)(uintptr_t)&lck_ticket_lock);
    __atomic_store_n(&r->owner, (uintptr_t)current_thread(), __ATOMIC_RELAXED);
    __atomic_store_n(&r->ctid, current_thread()->ctid, __ATOMIC_RELAXED);
    __atomic_store_n(&r->site, site, __ATOMIC_RELAXED);
    __atomic_store_n(&r->start, lock_get_timebase(), __ATOMIC_RELEASE);
}

static inline void
nx_pset_leave(lck_ticket_t *lock)
{
    if (!nx_pset_target(lock)) return;
    const unsigned cpu = cpu_number();
    if (cpu >= 8) return;
    struct nx_pset_record *r = &nx_pset_cpu[cpu];
    const uint64_t stamp = __atomic_load_n(&r->start, __ATOMIC_RELAXED);
    if (!stamp) return;
    const uint64_t now = lock_get_timebase();
    __atomic_store_n(&r->start, 0, __ATOMIC_RELEASE);
    if (now <= stamp || now - stamp > UINT32_MAX) return;
    const uint64_t elapsed = now - stamp;
    if (elapsed > (__atomic_load_n(&r->peak, __ATOMIC_RELAXED) >> 32)) {
        uint32_t site = __atomic_load_n(&r->site, __ATOMIC_RELAXED);
        __atomic_store_n(&r->peak, (elapsed << 32) | site, __ATOMIC_RELEASE);
    }
}

// Called only from the existing fatal handler. A race with a release,
// an owner change or a CPU mismatch leaves the sample unavailable.
static uint64_t
nx_pset_timeout(lck_ticket_t *lock, lck_spinlock_to_info_t info, uint64_t now)
{
    unsigned cpu = (unsigned)info->owner_cpu;
    if (!nx_pset_target(lock) || cpu >= 8 || !info->owner_thread_cur ||
        info->owner_thread_cur != info->owner_thread_orig) return 0;
    const struct nx_pset_record *r = &nx_pset_cpu[cpu];
    const uint64_t stamp = __atomic_load_n(&r->start, __ATOMIC_ACQUIRE);
    if (!stamp || now <= stamp || now - stamp > UINT32_MAX) return 0;
    const uint32_t site = __atomic_load_n(&r->site, __ATOMIC_RELAXED);
    const uint32_t ctid = __atomic_load_n(&r->ctid, __ATOMIC_RELAXED);
    if (__atomic_load_n(&r->owner, __ATOMIC_RELAXED) != info->owner_thread_cur ||
        ctid != os_atomic_load(&lock->lck_ticket_owner, relaxed)) return 0;
    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    if (__atomic_load_n(&r->start, __ATOMIC_RELAXED) != stamp) return 0;
    return ((now - stamp) << 32) | site;
}

void nx769j_pset_report(void);
#if defined(NX769J_RETAIN_WFI) && NX769J_RETAIN_WFI
extern unsigned nx769j_wfi_seen_mask(void);
#endif
void
nx769j_pset_report(void)
{
    // The periodic observer runs outside the scheduler. No logging on
    // the measured lock path. A peak is one indivisible time/site pair.
    uint64_t peak = 0;
    unsigned owner = 0;
    for (unsigned i = 0; i < 8; ++i) {
        uint64_t v = __atomic_load_n(&nx_pset_cpu[i].peak, __ATOMIC_ACQUIRE);
        if ((v >> 32) > (peak >> 32)) {
            peak = v;
            owner = i;
        }
    }
    unsigned retained = 0;
#if defined(NX769J_RETAIN_WFI) && NX769J_RETAIN_WFI
    retained = nx769j_wfi_seen_mask();
#endif
    if (peak) printf("NX769J PSET cpu=%u ticks=%u site=%x wfi=%x\n", owner,
        (unsigned)(peak >> 32), (unsigned)peak, retained);
#if defined(NX769J_PSET_TRACE) && NX769J_PSET_TRACE == 1 && !CONFIG_PV_TICKET
    uint64_t turns = __atomic_load_n(&nx_pset_deadline_handoffs, __ATOMIC_RELAXED);
    if (turns) printf("NX769J PSET handoffs=%llu\n", (unsigned long long)turns);
#endif
}
