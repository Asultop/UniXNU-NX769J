// SPDX-License-Identifier: BSD-2-Clause-Patent
// Secondary CPU bring-up report for the heartbeat: what XNU counts and what drivers/ArmCpu recorded per core.
//
// ArmCpu starts the seven secondary cores only with smp=1. Its per-core step: 1 nub started, 2 registered,
// 3 start thread running, 4 PSCI CPU_ON issued, 5 entered initCPU, 6 GIC redistributor ready, 7 running. The PSCI
// return code and the failure code show where a core stopped.
#include <stdint.h>
#include <stddef.h>
#include <IOKit/IOLib.h>
#include <pexpert/pexpert.h>
#include "SmpState.h"

extern "C" {
extern unsigned int processor_count;
extern volatile uint32_t armcpu_smp_running, armcpu_boot_mpidr;
extern volatile uint32_t armcpu_core_timer[8], armcpu_core_sgi[8];
}

// PSCI AFFINITY_INFO (SMC64), lowest_affinity_level = 0. Keep negative
// firmware replies intact. Never issue CPU_ON again from the reporter.
static int32_t affinityInfo(uint32_t mpidr)
{
	register uint64_t x0 __asm__("x0") = 0xc4000004;
	register uint64_t x1 __asm__("x1") = mpidr;
	register uint64_t x2 __asm__("x2") = 0;
	register uint64_t x3 __asm__("x3") = 0;
	__asm__ volatile("smc #0" : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3) : :
	    "x4", "x5", "x6", "x7", "x8", "x9", "x10", "x11", "x12", "x13", "x14", "x15", "x16", "x17", "cc", "memory");
	return static_cast<int32_t>(x0);
}

// ArmCpu increments core_sgi for both SGI 0 and the software-pended IPI SPIs.
// Sample only the driver's RAM counters. No GIC reads or synthetic interrupts.
static void reportInterrupts(const char *kind, const volatile uint32_t *counts)
{
	static_assert(nx769j_smp::Cpus == 8, "eight logical CPU counters");
	printf("NX769J IRQ %s %u %u %u %u %u %u %u %u\n", kind,
	    counts[0], counts[1], counts[2], counts[3], counts[4], counts[5], counts[6], counts[7]);
}

void
nx769j_smp_report(void)
{
	char text[200];
	size_t at = (size_t)snprintf(text, sizeof(text), "cpus %u avail %u | smp req %u run %u conduit %u boot 0x%x |",
	    processor_count, processor_avail_count, armcpu_smp_requested, armcpu_smp_running, armcpu_smp_conduit,
	    armcpu_boot_mpidr);
	for (unsigned i = 1; i < nx769j_smp::Cpus && at < sizeof(text); i++) {
		at += (size_t)snprintf(text + at, sizeof(text) - at, " %u:%u/%d/%u", i, armcpu_smp_step[i], armcpu_smp_psci_rc[i],
		    armcpu_smp_fail[i]);
	}
	printf("NX769J SMP %s\n", text);
	reportInterrupts("timer", armcpu_core_timer);
	reportInterrupts("ipi", armcpu_core_sgi);
	if (nx769j_smp::ready()) return;
	unsigned probe = 0;
	PE_parse_boot_argn("nx769j-psci", &probe, sizeof(probe));
	if (probe != 1) return;
	at = 0;
	for (unsigned i = 1; i < nx769j_smp::Cpus && at < sizeof(text); ++i) {
		if (!nx769j_smp::awaitingEntry(i)) continue;
		const int32_t state = affinityInfo(armcpu_smp_mpidr[i]);
		at += (size_t)snprintf(text + at, sizeof(text) - at, " %u:%d", i, state);
	}
	if (at) printf("NX769J PSCI affinity%s\n", text);
}
