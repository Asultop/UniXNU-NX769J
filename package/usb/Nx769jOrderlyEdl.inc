// SPDX-License-Identifier: MIT
// Resident observer bridge only. XNU owns the heartbeat cache line.
// CPU1 owns the command line and all USB and reset operations.
#include "../storage/Nx769jUfsShutdown.h"
extern int reboot_kernel(int, char *);
extern int nx769j_driver_parked(void);
void nx769j_cdc_orderly_finish(unsigned);
static thread_t nx_stop_thread;
static uint64_t nx_stop_token;

static thread_t nx_stop_owner(void)
{
    return __atomic_load_n(&nx_stop_thread, __ATOMIC_ACQUIRE);
}

#if defined(NX769J_AIR_CAPTURE) && NX769J_AIR_CAPTURE == 1
#include "Nx769jAirOutput.inc"
#endif

static int nx_stop_eligible(uint32_t state)
{
    const unsigned mode = state & (NX_UFS_SHADOW | NX_UFS_PHYSICAL);
    const unsigned required = NX_UFS_ADMITTED | NX_UFS_HFSX;
    const unsigned reject = NX_UFS_TRANSFER_ERROR | NX_UFS_SYNC_ERROR | NX_UFS_HW_ERROR |
        NX_UFS_SESSION_ERROR | NX_UFS_DRAIN_DONE;
    return (state & required) == required && !(state & reject) &&
        (mode == NX_UFS_SHADOW || mode == NX_UFS_PHYSICAL);
}

static void nx_stop_reply(uint32_t status)
{
    struct nx_early_console *m = &nx769j_cdc_mailbox;
    m->stop_status = status;
    __atomic_store_n(&m->stop_ack, nx_stop_token, __ATOMIC_RELEASE);
    early_publish(&m->stop_ack);
    barrier(NULL);
}

// Only the thread which requested the full BSD shutdown may select this
// destination. A normal user reboot or competing quick reboot is unchanged.
void nx769j_cdc_orderly_finish(unsigned busy)
{
    if (nx_stop_owner() != current_thread()) return;
    const uint32_t state = nx769j_ufs_shutdown_state();
    const uint32_t parked = nx769j_driver_parked() ? NX_STOP_GPU_PARKED : 0;
    nx_stop_reply(NX_STOP_QUIESCED | (busy ? NX_STOP_BUSY_BUFFERS : 0) | parked | state);
    // Driver shutdown already stopped heartbeat. CPU1 has its independent
    // expiry and can still complete the reset if the host detached.
    for (;;) __asm__ volatile("wfe");
}

static void nx_stop_worker(void *arg, wait_result_t result)
{
    (void)arg; (void)result;
    if (nx_stop_eligible(nx769j_ufs_shutdown_state()) &&
        __atomic_load_n(&cdc_heartbeat_running, __ATOMIC_ACQUIRE)) {
        __atomic_store_n(&nx_stop_thread, current_thread(), __ATOMIC_RELEASE);
#if defined(NX769J_AIR_CAPTURE) && NX769J_AIR_CAPTURE == 1
        nx_air_output();
#endif
        // No RB_QUICK, RB_NOSYNC or alternative reboot target. On success
        // the matching kern_shutdown hook hands off to CPU1 after quiesce.
        (void)reboot_kernel(0, NULL);
        __atomic_store_n(&nx_stop_thread, THREAD_NULL, __ATOMIC_RELEASE);
    }
    nx_stop_reply(NX_STOP_FAILED);
    thread_terminate(current_thread());
}

static void nx_stop_poll(void)
{
    struct nx_early_console *m = &nx769j_cdc_mailbox;
    if (nx_stop_token || !observer_active() || m->swipe_ready != NX_SWIPE_MAGIC) return;
    if (m->stop_ready != NX_STOP_MAGIC) {
        if (!nx_stop_eligible(nx769j_ufs_shutdown_state())) return;
        m->stop_ready = NX_STOP_MAGIC;
        early_publish(&m->stop_ready);
        barrier(NULL);
    }
    observer_invalidate(&m->stop_command);
    uint64_t token = __atomic_load_n(&m->stop_command, __ATOMIC_ACQUIRE);
    if (!token) return;
    nx_stop_token = token;
    m->stop_ready = 0;
    early_publish(&m->stop_ready);
    barrier(NULL);
    uint64_t hz;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(hz));
    const uint64_t now = counter_ticks(), start = token & ~1ull;
    thread_t thread = THREAD_NULL;
    if (!(token & 1) || !start || !hz || hz > UINT32_MAX || now < start || now - start > 16 * hz ||
        !nx_stop_eligible(nx769j_ufs_shutdown_state()) ||
        kernel_thread_start(nx_stop_worker, NULL, &thread) != KERN_SUCCESS) {
        nx_stop_reply(NX_STOP_FAILED);
        return;
    }
    thread_deallocate(thread);
}
