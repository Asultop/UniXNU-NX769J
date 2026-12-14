/* SPDX-License-Identifier: MIT */
/* D94AP only. Logical 1..6 map to physical 2..7. */
#pragma once
#include <stdint.h>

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

/* One worker owns the counters, load baselines and EPSS mappings. */
static inline void nx_observer_smp_sample(unsigned lost, unsigned report, unsigned control)
{
    static uint32_t timers[7], ipis[7];
    static unsigned last_state, reported, surveyed, gpu_sampled, gpu_checked, gpu_wait;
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
    const unsigned complete = ready == 0x7f && processor_count == 7 && processor_avail_count == 7 && armcpu_smp_running == 6;
    if (complete) {
        seen_timers |= timer_mask;
        seen_ipis |= ipi_mask;
    } else {
        seen_timers = seen_ipis = timer_mask = ipi_mask = 0;
    }
    if (!report) {
        if (control) nx769j_opp_tick(complete);
        return;
    }
    printf("NX769J SMP cpus=%u avail=%u running=%u ready=0x%x timer=0x%x ipi=0x%x cdc_busy=%u\n",
           processor_count, processor_avail_count, armcpu_smp_running, ready, timer_mask, ipi_mask, lost);
    if (!reported || last_state != ready || ready != 0x7f) {
        printf("NX769J SMP cpu=0 boot=0x%x observer=0x100\n", armcpu_boot_mpidr);
        for (unsigned i = 1; i < 7; ++i)
            printf("NX769J SMP cpu=%u target=0x%x seen=0x%x step=%u psci=%d fail=%u\n", i,
                   armcpu_smp_mpidr[i], armcpu_smp_seen_mpidr[i], armcpu_smp_step[i],
                   armcpu_smp_psci_rc[i], armcpu_smp_fail[i]);
        last_state = ready;
        reported = 1;
    }
    // Allow idle CPUs to demonstrate progress in different intervals.
    nx769j_opp_report(complete, seen_timers == 0x7f && seen_ipis == 0x7f);
    timer_mask = ipi_mask = 0;
    if (control) nx769j_opp_tick(complete);
    if (complete && !surveyed) {
        surveyed = 1;
        unsigned opt = 0;
        if (PE_parse_boot_argn("nx769j-adsp-ro", &opt, sizeof(opt)) && opt == 1)
            nx769j_adsp_survey();
    }
    // The staged image belongs to this worker. Retire it if topology or
    // timer progress cannot authorize a request, including early returns.
    if (gpu_checked && !gpu_sampled && !complete) {
        gpu_sampled = 1;
        nx769j_gpu_release_private();
    }
    if (complete && !gpu_sampled) {
        unsigned ro = 0, cx = 0;
        int observe = PE_parse_boot_argn("nx769j-gpu-ro", &ro, sizeof(ro));
        int request = PE_parse_boot_argn("nx769j-gpu-cx", &cx, sizeof(cx));
        if ((observe && request) || (!observe && !request) || (observe ? ro : cx) != 1) return;
        if (!gpu_checked) {
            gpu_checked = 1;
            if (!nx769j_gpu_preflight()) { gpu_sampled = 1; return; }
        }
        if (request) {
            // Bound the wait for all prerequisites, including timer and IPI
            // progress. Never retry a partial CX transaction.
            const unsigned active = control && seen_timers == 0x7f && seen_ipis == 0x7f;
            if (!active || !nx769j_opp_cx_ready()) {
                if (!gpu_wait++) {
                    if (active) printf("NX769J GPU CX deferred supply or thermal state\n");
                    else printf("NX769J GPU CX deferred SMP progress\n");
                }
                if (gpu_wait == 12) {
                    gpu_sampled = 1;
                    nx769j_gpu_release_private();
                    printf("NX769J GPU CX skipped after 12 reports\n");
                }
                return;
            }
        }
        gpu_sampled = 1;
        nx769j_gpu_survey(request ? 1 : 0);
        nx769j_gpu_release_private();
    }
}
