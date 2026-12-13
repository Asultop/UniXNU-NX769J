// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../SmpState.h"
#include <cassert>
#include <cstdio>

uint32_t processor_avail_count = 1;
volatile uint32_t armcpu_smp_requested = 1, armcpu_smp_conduit = 1;
volatile uint32_t armcpu_smp_step[8], armcpu_smp_fail[8], armcpu_smp_mpidr[8];
volatile int32_t armcpu_smp_psci_rc[8];

int main()
{
    using namespace nx769j_smp;
    // Replay the two 1/8 boots. Registration and CPU_ON alone cannot open DVFS.
    assert(!awaitingEntry(0) && !awaitingEntry(Cpus));
    for (unsigned c = 1; c < Cpus; ++c) {
        armcpu_smp_step[c] = 4;
        armcpu_smp_mpidr[c] = c << 8;
        assert(awaitingEntry(c));
    }
    assert(!ready());
    armcpu_smp_conduit = 2;
    assert(!awaitingEntry(1));
    armcpu_smp_conduit = 1;
    armcpu_smp_requested = 0;
    assert(!awaitingEntry(1));
    armcpu_smp_requested = 1;
    armcpu_smp_mpidr[1] = 0;
    assert(!awaitingEntry(1));
    armcpu_smp_mpidr[1] = 0x100;
    armcpu_smp_psci_rc[1] = -4;
    assert(!awaitingEntry(1));
    armcpu_smp_psci_rc[1] = 0;
    armcpu_smp_fail[1] = 1;
    assert(!awaitingEntry(1));
    armcpu_smp_fail[1] = 0;
    for (unsigned c = 1; c < Cpus; ++c) {
        armcpu_smp_step[c] = 7;
        assert(!awaitingEntry(c) && !ready());
    }
    processor_avail_count = Cpus;
    assert(ready());
    for (unsigned c = 1; c < Cpus; ++c) {
        armcpu_smp_step[c] = 6;
        assert(!ready() && !awaitingEntry(c));
        armcpu_smp_step[c] = 7;
        armcpu_smp_fail[c] = 2;
        assert(!ready());
        armcpu_smp_fail[c] = 0;
    }
    assert(ready());
    processor_avail_count = 7;
    assert(!ready());
    puts("PASS 1/8 and 8/8 SMP, late processor_up, failed secondary, PSCI query scope");
}
