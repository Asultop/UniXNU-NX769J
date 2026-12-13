// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

#include <stdint.h>

extern "C" {
extern uint32_t processor_avail_count;
extern volatile uint32_t armcpu_smp_requested, armcpu_smp_conduit;
extern volatile uint32_t armcpu_smp_step[8], armcpu_smp_fail[8], armcpu_smp_mpidr[8];
extern volatile int32_t armcpu_smp_psci_rc[8];
void nx769j_smp_report(void);
}

namespace nx769j_smp {
constexpr unsigned Cpus = 8;

// ArmCpu registers a processor before CPU_ON. Step 7 precedes processor_up(),
// and the boot CPU never goes through the secondary steps. Check both sources.
inline bool ready()
{
	if (__atomic_load_n(&processor_avail_count, __ATOMIC_ACQUIRE) != Cpus) return false;
	for (unsigned c = 1; c < Cpus; ++c) {
		if (armcpu_smp_step[c] != 7 || armcpu_smp_fail[c]) return false;
	}
	return true;
}

// NX769J uses the SMC conduit and Aff1 holds the core number. Only query
// targets between CPU_ON and initCPU with no reported error.
inline bool awaitingEntry(unsigned c)
{
	return c > 0 && c < Cpus && armcpu_smp_requested == 1 && armcpu_smp_conduit == 1 &&
	    armcpu_smp_step[c] == 4 && !armcpu_smp_fail[c] && armcpu_smp_psci_rc[c] == 0 &&
	    armcpu_smp_mpidr[c] == (c << 8);
}
} // namespace nx769j_smp
