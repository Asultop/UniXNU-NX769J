// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host execution of the production DVFS source with deterministic XNU/EPSS shims.
#define NX769J_DVFS_HOST_TEST 1
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

using vm_offset_t = uintptr_t;
using vm_size_t = size_t;
using kern_return_t = int;
using wait_result_t = int;
using thread_t = void *;
using thread_continue_t = void (*)(void *, wait_result_t);
constexpr kern_return_t KERN_SUCCESS = 0;
struct processor { unsigned id; };
void IOSleep(unsigned);
void PE_parse_boot_argn(const char *, void *, unsigned);
extern "C" {
uint32_t processor_avail_count;
volatile uint32_t armcpu_smp_requested, armcpu_smp_conduit;
volatile uint32_t armcpu_smp_step[8], armcpu_smp_fail[8], armcpu_smp_mpidr[8];
volatile int32_t armcpu_smp_psci_rc[8];
}
#include "../CpuDvfs.cpp"

namespace {
uint32_t epss[4][1024]{};
uint8_t fuse[0x2000]{};
processor cpus[8]{};
unsigned mode = 1, thermal = 0, cycle = 0, readyAt = 3, offlineAt = 0, recoverAt = 0;
unsigned totalReads = 0;
unsigned beforeOffline = 0;
bool disabledSmp = false, failOne = false, terminated = false, frozen = false;
struct StopSimulation {};
unsigned requests()
{
	unsigned total = 0;
	for (const Domain &d : gDomain) total += d.requests;
	return total;
}
void setReady(bool value)
{
	if (value) {
		processor_avail_count = 8;
		for (unsigned i = 1; i < 8; ++i) {
			armcpu_smp_step[i] = 7;
			armcpu_smp_fail[i] = (failOne && i == 7) ? 1 : 0;
		}
	} else {
		processor_avail_count = 7;
		armcpu_smp_step[3] = 4;
	}
}
}

void PE_parse_boot_argn(const char *name, void *value, unsigned)
{
	if (!strcmp(name, "nx769j-dvfs")) *static_cast<unsigned *>(value) = mode;
	if (!strcmp(name, "nx769j-tsens")) *static_cast<unsigned *>(value) = thermal;
}

void IOSleep(unsigned)
{
	// Check the last interval before changing the topology for the next one.
	if (!nx769j_smp::ready()) assert(requests() == beforeOffline);
	++cycle;
	if (cycle == readyAt) setReady(true);
	if (cycle == offlineAt) {
		beforeOffline = requests();
		assert(beforeOffline == 4);
		setReady(false);
	}
	if (cycle == recoverAt) setReady(true);
	// One baseline and three idle samples cannot satisfy four low samples.
	if (recoverAt && cycle == recoverAt + 4) assert(requests() == beforeOffline);
	if (recoverAt && cycle == recoverAt + 5) assert(requests() == beforeOffline + 4);
	if (cycle >= (offlineAt ? 17u : 11u)) throw StopSimulation{};
}

extern "C" {
vm_offset_t ml_io_map(vm_offset_t address, vm_size_t)
{
	if (address == kQfprom) return reinterpret_cast<vm_offset_t>(fuse);
	if (address >= kEpss && address < kEpss + 4 * 0x1000)
		return reinterpret_cast<vm_offset_t>(epss[(address - kEpss) / 0x1000]);
	return 0;
}
processor *cpu_to_processor(int id)
{
	if (id < 0 || id >= 8) return nullptr;
	cpus[id].id = static_cast<unsigned>(id);
	return &cpus[id];
}
void processor_cpu_load_info(processor *cpu, unsigned *ticks)
{
	assert(nx769j_smp::ready() && cpu->id < 8);
	for (unsigned i = 0; i < 4; ++i) assert(ticks[i] == 0);
	++totalReads;
	// Emulate XNU's additive, monotonic counters. Idle time also passes
	// between the last online sample and the new baseline.
	const unsigned busyUntil = offlineAt ? offlineAt - 1 : cycle;
	const unsigned work = frozen ? 1 : (cycle < busyUntil ? cycle : busyUntil);
	ticks[0] += work * 100;
	if (!frozen) ticks[2] += (cycle - work) * 100;
}
uint64_t mach_absolute_time(void) { return 1000000000ull; }
void absolutetime_to_nanoseconds(uint64_t value, uint64_t *result) { *result = value; }
void thread_deallocate(thread_t) {}
thread_t current_thread(void) { return nullptr; }
kern_return_t thread_terminate(thread_t) { terminated = true; return KERN_SUCCESS; }
kern_return_t kernel_thread_start(thread_continue_t fn, void *arg, thread_t *thread)
{
	*thread = reinterpret_cast<void *>(1);
	try { fn(arg, 0); } catch (const StopSimulation &) {}
	return KERN_SUCCESS;
}
void nx769j_smp_report(void) {}
}

int main(int argc, char **argv)
{
	if (argc < 2) return 2;
	const char *scenario = argv[1];
	if (!strcmp(scenario, "late-governor")) { mode = 1; offlineAt = 5; recoverAt = 8; }
	else if (!strcmp(scenario, "fixed-late")) mode = 2;
	else if (!strcmp(scenario, "fixed-disabled")) { mode = 2; disabledSmp = true; }
	else if (!strcmp(scenario, "secondary-failed")) { mode = 1; failOne = true; }
	else if (!strcmp(scenario, "report-only")) mode = 0;
	else if (!strcmp(scenario, "no-delta")) frozen = true;
	else if (!strcmp(scenario, "thermal-hold")) { thermal = 2; readyAt = 0; }
	else if (!strcmp(scenario, "thermal-late")) thermal = 2;
	else return 2;
	processor_avail_count = 1;
	armcpu_smp_requested = disabledSmp ? 0 : 1;
	armcpu_smp_conduit = 1;
	for (unsigned i = 1; i < 8; ++i) { armcpu_smp_step[i] = 4; armcpu_smp_mpidr[i] = i << 8; }
	// Three non-boost rows followed by a boost row and a duplicate terminator.
	for (auto &domain : epss) {
		domain[0] = 1;
		domain[0x100 / 4] = 0x40020010;
		domain[0x104 / 4] = 0x40020020;
		domain[0x108 / 4] = 0x40020030;
		domain[0x10c / 4] = 0x40010040;
		domain[0x110 / 4] = 0x40010040;
		domain[0x320 / 4] = 1;
	}
	nx769j_dvfs_start();
	const unsigned total = requests();
	if (offlineAt) {
		assert(cycle == 17 && totalReads == 88 && total == 8);
	} else if (mode == 2 && !disabledSmp) {
		assert(total == 4 && !totalReads && terminated);
		for (auto &d : epss) assert(d[0x320 / 4] == 2);
	} else if (frozen) {
		assert(total == 0 && totalReads == 64);
	} else if (thermal && readyAt) {
		assert(total == 4 && totalReads == 64);
		for (auto &d : epss) assert(d[0x320 / 4] == 0);
	} else {
		assert(!total && !totalReads);
		assert(cycle == (failOne || thermal ? 11u : 0u));
	}
	printf("PASS %s cycles=%u requests=%u reads=%u\n", scenario, cycle, total, totalReads);
}
