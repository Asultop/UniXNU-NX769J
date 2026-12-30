// SPDX-License-Identifier: BSD-2-Clause-Patent
// Optional host comparison. Never link Fuxi policy or register definitions into NX769J.
#include <cassert>
#include <cstdio>
#include <cstdint>
#include "GpuDcvsPolicy.h"
#include "ArmCpu/ArmCpuPsciIdle.h"
#include "GopFramebuffer/NativeLatchSchedule.h"
#include "ShengUfs/CompletionWait.h"
#include "../FrameBandwidth.h"

static void renderBurst() {
    ShengGpuDcvsSpan span{};
    sheng_gpu_dcvs_span_init(&span, 3);
    nx769j_frame::Bandwidth bus{};
    constexpr uint64_t ms = 1000000;
    uint64_t stamp = ms, jobs = 1, ticks = 1;
    auto demand = [&](uint64_t now, unsigned mv = 4100, int peak = 510) {
        return bus.demand(nx769j_frame::Vote::Render, mv, peak, now, stamp, jobs, ticks);
    };
    auto sample = [&](unsigned dt, unsigned active, bool high, unsigned pm) {
        const auto window = sheng_gpu_dcvs_span_record(&span, active * ms, dt * ms, 578, active != 0);
        stamp += dt * ms;
        ticks += active * 19200;
        if (active) ++jobs;
        const bool raised = demand(stamp);
        std::printf("%u,%u,%u,%llu,%d\n", dt, active, window.busy_pm,
                    (unsigned long long)window.need_mhz, int(raised));
        assert(window.busy_pm == pm && raised == high);
    };
    std::puts("elapsed_ms,busy_ms,fuxi_busy_per_mille,fuxi_need_mhz,nx_bw4_eligible");
    sample(100, 0, false, 0);
    sample(100, 0, false, 0);
    sample(16, 8, false, 500);
    assert(!demand(stamp + ms));  // A duplicate poll is not a second retirement.
    sample(16, 8, true, 500);
    sample(32, 8, false, 375);
    sample(16, 4, false, 312);
    sample(16, 4, true, 250);
    assert(!demand(stamp, 3650));
    sample(16, 4, false, 250);
    sample(16, 4, false, 250);
    sample(16, 4, true, 250);
    assert(!demand(stamp, 4100, 550));
}

int main() {
    renderBurst();
    armcpu_psci_core cpu{};
    armcpu_psci_record_exit(&cpu, 8000);
    armcpu_psci_record_exit(&cpu, 8000);
    auto idle = [&](int render) {
        return armcpu_psci_should_enter(&cpu, ARMCPU_PSCI_MODE_ADAPTIVE, 2, 1, 1, 0, 0, render);
    };
    assert(idle(0) && !idle(1));
    using namespace native_latch;
    Config cfg{true, true, 8333, 300, 150};
    uint64_t anchor = 1000;
    auto first = planArm(cfg, anchor, 2000, true);
    assert(first.coarseWake && first.deadline == 9033);
    assert(finishLatch(true, false, false, 9400, anchor, first.coarseWake)
           == LatchOutcome::CoarseOvershoot);
    assert(!anchor && planArm(cfg, anchor, 9400, true).deadline == 9550);
    for (unsigned busy = 0; busy <= 32; ++busy) {
        // The Frame NativeUfs.cpp call site inlines this cutoff.
        auto budget = ufsAdaptiveSpinTicks(100, busy);
        assert(budget == (busy >= 6 ? 0u : 100u));
        assert(ufsWaitStep(kUfsWaitSpin, true, true, false, 1, budget)
               == (busy >= 6 ? UfsWaitStep::Sleep : UfsWaitStep::Spin));
        assert(ufsWaitStep(kUfsWaitSpin, false, true, false, 1, budget) == UfsWaitStep::Pause);
    }
}
