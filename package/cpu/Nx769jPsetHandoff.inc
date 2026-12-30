// SPDX-License-Identifier: MIT
// The existing poll can exhaust its last batch just before the releaser
// advances cticket. Do the terminal observation with the waiter's local
// reservation, before publishing a system-wide spinlock timeout.
static hw_spin_timeout_status_t
nx_pset_expired(__unused void *lock, __unused hw_spin_timeout_t to, __unused hw_spin_state_t state)
{
    return HW_LOCK_TIMEOUT_RETURN;
}

static const struct hw_spin_policy nx_pset_handoff_policy = {
    .hwsp_name = "lck_ticket_lock",
    .hwsp_timeout = &TICKET_LOCK_PANIC_TIMEOUT,
    .hwsp_lock_offset = offsetof(lck_ticket_t, tu),
    .hwsp_op_timeout = nx_pset_expired,
};

static __attribute__((noinline)) hw_lck_ticket_t
nx_pset_handoff(hw_lck_ticket_t *lock, uint8_t reserved, hw_spin_timeout_t to,
    hw_spin_state_t state)
{
    lck_ticket_t *ticket = &pset_for_id(0)->sched_lock;
    hw_lck_ticket_t observed;
    // Acquire pairs with the unlock's release increment. The owner field
    // alone never grants ownership. The outstanding reservation prevents
    // cticket from advancing past our turn until we release it.
    observed.lck_value = os_atomic_load(&lock->lck_value, acquire);
    uint8_t depth = (uint8_t)(observed.nticket - observed.cticket);
    if (lock != &ticket->tu || ticket->lck_ticket_type != LCK_TYPE_TICKET ||
        observed.lck_type != LCK_TYPE_TICKET || !observed.lck_valid || observed.lck_is_pv ||
        observed.cticket != reserved || !depth || depth > MAX_CPUS ||
        os_atomic_load(&ticket->lck_ticket_owner, relaxed) != 0) {
        lck_ticket_timeout_panic(ticket, to, state);
    }
    __atomic_fetch_add(&nx_pset_deadline_handoffs, 1, __ATOMIC_RELAXED);
    return observed;
}
