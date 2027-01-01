/* SPDX-License-Identifier: MIT */
/* D94AP only. Logical 1..6 map to physical 2..7. */
#pragma once
#include <stdint.h>

/* Indexed by physical Aff1, including the reserved observer slot. */
__attribute__((aligned(64), used)) volatile uint32_t nx769j_secondary_progress[8][16] = {{1}};
extern void nx769j_adsp_survey(void);
extern unsigned nx769j_gpu_preflight(void);
extern void nx769j_gpu_release_private(void);
extern unsigned nx769j_opp_cx_ready(void);
extern void nx769j_gpu_survey(unsigned prepare_cx);
extern void nx769j_opp_tick(unsigned ready);
extern void nx769j_opp_report(unsigned ready, unsigned active);
extern unsigned int processor_count;
extern uint32_t processor_avail_count;
extern volatile uint32_t armcpu_smp_running, armcpu_boot_mpidr;
extern volatile uint32_t armcpu_smp_step[8], armcpu_smp_fail[8];
extern volatile uint32_t armcpu_smp_mpidr[8], armcpu_smp_seen_mpidr[8];
extern volatile int32_t armcpu_smp_psci_rc[8];
extern volatile uint32_t armcpu_core_timer[8], armcpu_core_sgi[8];

/* Independent report budgets. A controlled worker sleeps 50 ms per tick. */
enum { NX_OBSERVER_REPORT_LIMIT = 12, NX_GPU_POLL_TICKS = 20 };

/* Preflight runs only on a complete report. Only CX can remain pending. */
static inline void nx_observer_gpu_sample(unsigned report, unsigned control, unsigned complete,
                                          unsigned ready, unsigned seen_timers, unsigned seen_ipis)
{
    enum { GpuNew, GpuPending, GpuDone };
    enum { GateOpen, GateControl, GateSmp, GateOpp };
    static unsigned state, reports, ticks, last_gate;
    if (state == GpuDone) return;
    if (!complete) {
        if (state == GpuPending) {
            state = GpuDone;
            nx769j_gpu_release_private();
            printf("NX769J GPU CX skipped reason=topology reports=%u ready=0x%x cpus=%u avail=%u running=%u\n",
                   reports, ready, processor_count, processor_avail_count, armcpu_smp_running);
        }
        return;
    }

    // Only an active report can start EPSS. Once it has checked OPP, poll
    // at most once per nominal second. Each rejection can print CX blocked.
    if (!report && (last_gate != GateOpp || !control || ++ticks < NX_GPU_POLL_TICKS)) return;
    ticks = 0;
    if (report) ++reports;
    if (state == GpuNew) {
        unsigned ro = 0, cx = 0;
        const int observe = PE_parse_boot_argn("nx769j-gpu-ro", &ro, sizeof(ro));
        const int request = PE_parse_boot_argn("nx769j-gpu-cx", &cx, sizeof(cx));
        state = GpuDone;
        if (!observe && !request) return;
        if ((observe && request) || (observe ? ro : cx) != 1) {
            printf("NX769J GPU skipped reason=mode\n");
            return;
        }
        if (!nx769j_gpu_preflight()) {
            // Failed preflight frees its own scratch before returning.
            if (request) printf("NX769J GPU CX skipped reason=preflight\n");
            else printf("NX769J GPU RO skipped reason=preflight\n");
            return;
        }
        if (observe) {
            nx769j_gpu_survey(0);
            nx769j_gpu_release_private();
            return;
        }
        state = GpuPending;
    }

    unsigned gate = GateOpen;
    if (!control) gate = GateControl;
    else if (seen_timers != 0x7f || seen_ipis != 0x7f) gate = GateSmp;
    else if (!nx769j_opp_cx_ready()) gate = GateOpp;
    if (gate != GateOpen) {
        const char *reason = gate == GateControl ? "control" : gate == GateSmp ? "smp" : "opp";
        if (reports == NX_OBSERVER_REPORT_LIMIT) {
            state = GpuDone;
            nx769j_gpu_release_private();
            printf("NX769J GPU CX skipped after %u reports reason=%s seen_timer=0x%x seen_ipi=0x%x\n",
                   reports, reason, seen_timers, seen_ipis);
        } else if (gate != last_gate) {
            last_gate = gate;
            printf("NX769J GPU CX deferred reason=%s reports=%u seen_timer=0x%x seen_ipi=0x%x\n",
                   reason, reports, seen_timers, seen_ipis);
        }
        return;
    }

    // A dispatch can refuse or make a partial change. Never retry it or
    // consume the CDC decoder's GPU CX status slot with this marker.
    state = GpuDone;
    printf("NX769J GPU dispatch mode=cx reports=%u poll=%u\n", reports, report ? 0u : 1u);
    nx769j_gpu_survey(1);
    nx769j_gpu_release_private();
}

/* One worker owns the counters, load baselines and EPSS mappings. */
static inline void nx_observer_smp_sample(unsigned lost, unsigned report, unsigned control)
{
    static uint32_t timers[7], ipis[7];
    static unsigned last_state, reported, adsp_checked, adsp_remaining;
    static unsigned timer_mask, ipi_mask, seen_timers, seen_ipis;
    unsigned ready = 0;
    for (unsigned i = 0; i < 7; ++i) {
        uint32_t t = armcpu_core_timer[i], p = armcpu_core_sgi[i];
        if (t != timers[i]) timer_mask |= 1u << i;
        if (p != ipis[i]) ipi_mask |= 1u << i;
        timers[i] = t;
        ipis[i] = p;
        if (i == 0 ? !(armcpu_boot_mpidr & 0xffff) :
            (armcpu_smp_step[i] == 7 && !armcpu_smp_fail[i] && !armcpu_smp_psci_rc[i] &&
             armcpu_smp_mpidr[i] == ((i + 1) << 8) &&
             (armcpu_smp_seen_mpidr[i] & 0xffff) == armcpu_smp_mpidr[i])) ready |= 1u << i;
    }
    // ArmCpu 7620b651 increments this diagnostic with a shared load/add/store.
    // Concurrent secondaries can lose an increment. Keep the raw value visible.
    const unsigned running = armcpu_smp_running;
    const unsigned complete = ready == 0x7f && processor_count == 7 && processor_avail_count == 7;
    if (complete) {
        seen_timers |= timer_mask;
        seen_ipis |= ipi_mask;
    } else {
        seen_timers = seen_ipis = timer_mask = ipi_mask = 0;
    }
    const unsigned active = seen_timers == 0x7f && seen_ipis == 0x7f;
    // Read TSENS on a verified topology. On a count mismatch, require independent
    // progress on every logical CPU before admitting the other board operations.
    const unsigned admitted = complete && (running == 6 || (running && running < 6 && active));
    if (report) {
        if (complete && running != 6)
            printf("NX769J SMP count running=%u verified=6\n", running);
        printf("NX769J SMP cpus=%u avail=%u running=%u ready=0x%x timer=0x%x ipi=0x%x cdc_busy=%u\n",
               processor_count, processor_avail_count, running, ready, timer_mask, ipi_mask, lost);
        if (!reported || last_state != ready || ready != 0x7f) {
            printf("NX769J SMP cpu=0 boot=0x%x observer=0x100\n", armcpu_boot_mpidr);
            for (unsigned i = 1; i < 7; ++i)
                printf("NX769J SMP cpu=%u target=0x%x seen=0x%x step=%u psci=%d fail=%u reset=%u\n", i,
                       armcpu_smp_mpidr[i], armcpu_smp_seen_mpidr[i], armcpu_smp_step[i],
                       armcpu_smp_psci_rc[i], armcpu_smp_fail[i], nx769j_secondary_progress[i + 1][0]);
            last_state = ready;
            reported = 1;
        }
        // Allow idle CPUs to demonstrate progress in different intervals.
        nx769j_opp_report(complete, admitted && active);
        timer_mask = ipi_mask = 0;
    }
    if (control) nx769j_opp_tick(admitted);
    // Arm once on the first complete report. Losing topology on any tick
    // cancels the remaining scans, even if the next report looks healthy.
    if (!admitted) adsp_remaining = 0;
    if (report && admitted && !adsp_checked) {
        adsp_checked = 1;
        unsigned opt = 0;
        if (PE_parse_boot_argn("nx769j-adsp-ro", &opt, sizeof(opt)) && opt == 1)
            adsp_remaining = NX_OBSERVER_REPORT_LIMIT;
    }
    if (report && adsp_remaining) {
        --adsp_remaining;
        nx769j_adsp_survey();
    }
    nx_observer_gpu_sample(report, control, admitted, ready, seen_timers, seen_ipis);
}
