// SPDX-License-Identifier: BSD-2-Clause-Patent
// Compile only with the osfmk thread.c recipe of the linked 24A446 XNU.
#include <kern/thread.h>
#include <kern/recount.h>
#include <machine/machine_routines.h>
#include "Nx769jGpuRunnable.h"

// Same interrupt bracket as thread_get_runtime_self. Sample only the caller.
// While runnable, timer_grab + (now - tstamp) is elapsed runnable time.
// The difference tstamp - timer_grab stays constant across preemption and
// quantum updates. It advances only while the thread is not runnable.
uint64_t
nx769j_gpu_runtime_self(struct Nx769jRunnable *out)
{
    thread_t self = current_thread();
    boolean_t saved = ml_set_interrupts_enabled(FALSE);
    uint64_t cpu = recount_current_thread_time_mach();
    uint64_t stamp = self->runnable_timer.tstamp;
    uint64_t elapsed = timer_grab(&self->runnable_timer);
    uint64_t made = self->last_made_runnable_time;
    uint64_t away = self->last_run_time;
    uint32_t switches = self->c_switch, migrations = self->p_switch;
    ml_set_interrupts_enabled(saved);

    out->blockedBase = stamp && stamp >= elapsed ? stamp - elapsed : UINT64_MAX;
    // A runnable switch-out sets made == away. It loses any earlier wake.
    out->lastWake = away && made > away && made <= stamp ? made : 0;
    out->switches = switches;
    out->migrations = migrations;
    return cpu;
}
