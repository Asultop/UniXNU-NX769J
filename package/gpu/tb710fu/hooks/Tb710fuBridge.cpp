// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J Resident inputs for the TB710FU A750 policy ABI. No MMIO or votes.
#include <IOKit/IOLib.h>
#include <kern/clock.h>
#include <kern/sched_prim.h>
#include <kern/thread.h>
#include <mach/mach_time.h>
#include <machine/machine_routines.h>
#include "Tb710fuPowerPolicy.h"
#include "Nx769jDisplayVote.h"
#include "Nx769jResident.h"

extern "C" {
int get_preemption_level(void);
uint64_t nx769j_last_touch_abs(void);
uint64_t nx769j_tb_vote_receipt(void);
bool nx769j_producer_closed(void);
unsigned nx769j_dpu_pipe_mask(void);
unsigned native_legacy_refresh_hz(void);
extern struct nx_resident_page nx769j_resident_page;
}

namespace {
using Vote = nx769j_gpu::DisplayVote;
uint64_t interaction;
uint64_t lastLatch;

bool recent(uint64_t stamp, uint64_t now, uint64_t limitNs)
{
    if (!stamp || now < stamp) return false;
    uint64_t elapsed = 0;
    absolutetime_to_nanoseconds(now - stamp, &elapsed);
    return elapsed < limitNs;
}

// This is only the tablet governor's UI eligibility gate. The inherited
// OLED has no verified brightness readback. Never export a power state,
// infer luminance from pixels, or use this gate to grant an NX vote.
bool activeDisplay(uint64_t now)
{
    const auto &page = nx769j_resident_page;
    if (page.magic != NX_SERVICE_MAGIC || page.version != 1 || page.size != sizeof(page) ||
        __atomic_load_n(&page.display_ack, __ATOMIC_ACQUIRE) != 1 ||
        __atomic_load_n(&page.stop, __ATOMIC_ACQUIRE) ||
        nx769j_dpu_pipe_mask() != 3 || native_legacy_refresh_hz() != 120 ||
        nx769j_producer_closed()) return false;
    return recent(__atomic_load_n(&lastLatch, __ATOMIC_ACQUIRE), now, Vote::HoldNs);
}
} // namespace

// The serialized NX copy worker publishes this after hardware confirmation
// and clears it at pause, disable, and restoration. A request cannot set it.
extern "C" void nx769j_tb_latch(uint64_t when)
{
    __atomic_store_n(&lastLatch, when, __ATOMIC_RELEASE);
}

extern "C" bool tb710fu_backlight_is_off(void)
{
    return !activeDisplay(mach_absolute_time());
}

extern "C" uint64_t tb710fu_touch_last_mach(void)
{
    // The strong Goodix provider filters failed reports and stationary repeats.
    const uint64_t stamp = nx769j_last_touch_abs();
    return stamp <= mach_absolute_time() ? stamp : 0;
}

extern "C" int tb710fu_power_mode(void)
{
    // Map acknowledged NX policy to a TB scheduling hint. The original
    // Resident owner still evaluates supply, cooling, heartbeat and HFI.
    const uint64_t receipt = nx769j_tb_vote_receipt();
    if (!recent(receipt & ~15ull, mach_absolute_time(), 16000000ull) ||
        tb710fu_backlight_is_off()) return TbPower::Saver;
    switch (receipt & 15u) {
    case Vote::Interactive: return TbPower::Performance;
    case Vote::Render: return TbPower::Balanced;
    default: return TbPower::Saver;
    }
}

extern "C" void tb710fu_interaction_started(uint64_t now)
{
    // Wake-only. Neither the display nor an input hint creates a touch.
    if (!now || now > mach_absolute_time()) return;
    uint64_t last = __atomic_load_n(&interaction, __ATOMIC_ACQUIRE);
    while (now > last) {
        if (__atomic_compare_exchange_n(&interaction, &last, now, false,
                                        __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
            (void)thread_wakeup(event_t(&interaction));
            break;
        }
    }
}

extern "C" void tb710fu_governor_wait(unsigned ms, uint64_t lastSample)
{
    if (!ms || ml_at_interrupt_context() || !ml_get_interrupts_enabled() ||
        !current_thread() || get_preemption_level() != 0) return;
    // NX supervision must run at its normal cadence even when a tablet
    // policy asks for a long, idle-panel wait. A current high ACK already
    // covers the leading edge. Keep the running poll unchanged in that case.
    if (ms > 8u) ms = 8u;
    if (ms <= 6u || tb710fu_power_mode() == TbPower::Performance) {
        IOSleep(ms);
        return;
    }
    if (assert_wait_timeout(event_t(&interaction), THREAD_UNINT, ms, NSEC_PER_MSEC) != THREAD_WAITING)
        return;
    if (__atomic_load_n(&interaction, __ATOMIC_ACQUIRE) > lastSample)
        (void)clear_wait(current_thread(), THREAD_AWAKENED);
    else
        (void)thread_block(THREAD_CONTINUE_NULL);
}
