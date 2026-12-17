/* SPDX-License-Identifier: MIT */
/* Drive the same C sampler as Nx769jPanel without a kernel or MMIO. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static int PE_parse_boot_argn(const char *key, unsigned *value, unsigned size);
#include "../ObserverSmp.h"

unsigned processor_count = 7;
uint32_t processor_avail_count = 7;
volatile uint32_t armcpu_smp_running = 6, armcpu_boot_mpidr = 0x81000000;
volatile uint32_t armcpu_smp_step[8], armcpu_smp_fail[8];
volatile uint32_t armcpu_smp_mpidr[8], armcpu_smp_seen_mpidr[8];
volatile int32_t armcpu_smp_psci_rc[8];
volatile uint32_t armcpu_core_timer[8], armcpu_core_sgi[8];

static unsigned adsp, scans, reporting, thermal;
static unsigned gpu_ro, gpu_cx = 1, fail_preflight, control = 1;
static int PE_parse_boot_argn(const char *key, unsigned *value, unsigned size)
{
    assert(size == sizeof(*value));
    if (!strcmp(key, "nx769j-adsp-ro")) *value = adsp;
    else if (!strcmp(key, "nx769j-gpu-ro")) *value = gpu_ro;
    else if (!strcmp(key, "nx769j-gpu-cx")) *value = gpu_cx;
    else return 0;
    return *value != 0;
}

static unsigned held, preflights, surveys, releases, allowed, mapped, ticked, checks;
void nx769j_adsp_survey(void)
{
    assert(adsp == 1 && reporting && processor_avail_count == 7 && scans < 12);
    ++scans;
}
unsigned nx769j_gpu_preflight(void)
{
    assert(!held && !preflights);
    ++preflights;
    if (fail_preflight) return 0;
    held = 1;
    return 1;
}
void nx769j_gpu_release_private(void)
{
    assert(held && !releases);
    ++releases;
    held = 0;
    puts("NX769J GPU GMU released private=1 mapped=0");
}
void nx769j_opp_report(unsigned ready, unsigned active)
{
    if (ready) ++thermal;
    if (ready && active) mapped = 1;
}
void nx769j_opp_tick(unsigned ready) { ticked = ready; }
unsigned nx769j_opp_cx_ready(void)
{
    assert(held && ticked && mapped);
    ++checks;
    // Match the governor's one diagnostic per rejected check.
    if (!allowed) puts("NX769J GPU CX blocked map=1 supply=0 mv=3537 good=0 trip=0 stale=0 domains=0x0 sensors=0x0");
    return allowed;
}
void nx769j_gpu_survey(unsigned cx)
{
    assert(held && !surveys && cx == gpu_cx);
    ++surveys;
    if (!cx) return;
    assert(ticked && mapped && allowed);
    puts("NX769J GPU CX status=4 writes=1"); // Simulate a partial transaction.
}

static void sample(unsigned report, unsigned timers, unsigned ipis)
{
    for (unsigned i = 0; i < 7; ++i) {
        if (timers & (1u << i)) ++armcpu_core_timer[i];
        if (ipis & (1u << i)) ++armcpu_core_sgi[i];
    }
    reporting = report;
    ticked = 0;
    nx_observer_smp_sample(0, report, control);
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    for (unsigned i = 1; i < 7; ++i) {
        armcpu_smp_step[i] = 7;
        armcpu_smp_mpidr[i] = (i + 1) << 8;
        armcpu_smp_seen_mpidr[i] = 0x81000000 | armcpu_smp_mpidr[i];
    }
    if (!strcmp(argv[1], "ram42")) {
        armcpu_smp_running = 5;
        allowed = adsp = 1;
        sample(1, 0, 0);
        assert(thermal == 1 && !mapped && !preflights && !scans);
        sample(1, 0x7f, 0x3f);
        assert(thermal == 2 && !mapped && !preflights && !scans);
        // A mismatched MPIDR clears previous activity, even between reports.
        armcpu_smp_seen_mpidr[6] = 0x81000100;
        sample(0, 0, 0);
        assert(!ticked);
        armcpu_smp_seen_mpidr[6] = 0x81000700;
        sample(1, 0, 0x40);
        assert(thermal == 3 && !mapped && !preflights && !scans);
        sample(1, 0x7f, 0x3f);
        assert(thermal == 4 && mapped && ticked && surveys == 1 && scans == 1);
        armcpu_smp_psci_rc[3] = -1;
        sample(1, 0x7f, 0x7f);
        assert(thermal == 4 && !ticked && scans == 1);
        armcpu_smp_psci_rc[3] = 0;
        armcpu_smp_step[4] = 6;
        sample(1, 0x7f, 0x7f);
        assert(thermal == 4 && !ticked && scans == 1);
    } else if (!strcmp(argv[1], "ram32")) {
        /* First two masks from RAM32. Model a governor that stays closed. */
        sample(1, 0x0f, 0x7e);
        // Even if progress arrives early, only a report can map EPSS.
        for (unsigned i = 0; i < 59; ++i) sample(0, 0x7f, 0x7f);
        assert(!checks);
        sample(1, 0x7f, 0x7f);
        for (unsigned i = 3; i <= 12; ++i) {
            assert(held && !surveys);
            sample(1, 0x7f, 0x1f);
        }
        assert(!held && releases == 1);
        allowed = 1;
        sample(1, 0x7f, 0x7f);
        assert(preflights == 1 && !surveys && releases == 1);
    } else if (!strcmp(argv[1], "last")) {
        for (unsigned i = 1; i < 12; ++i) sample(1, 0x7f, 0x7f);
        assert(held && !surveys && checks == 11);
        allowed = 1;
        sample(1, 0, 0);
        sample(1, 0x7f, 0x7f);
        assert(!held && checks == 12 && surveys == 1 && releases == 1);
    } else if (!strcmp(argv[1], "control")) {
        control = 0;
        for (unsigned i = 0; i < 13; ++i) sample(1, 0x7f, 0x7f);
        assert(!checks && !surveys && releases == 1 && !held);
    } else if (!strcmp(argv[1], "ro")) {
        gpu_ro = 1;
        gpu_cx = control = 0;
        sample(1, 0, 0);
        sample(1, 0x7f, 0x7f);
        assert(!checks && surveys == 1 && releases == 1 && !held);
    } else if (!strcmp(argv[1], "preflight")) {
        fail_preflight = 1;
        sample(1, 0x7f, 0x7f);
        fail_preflight = 0;
        sample(1, 0x7f, 0x7f);
        assert(preflights == 1 && !checks && !surveys && !releases && !held);
    } else if (!strcmp(argv[1], "conflict") || !strcmp(argv[1], "off")) {
        gpu_ro = gpu_cx = !strcmp(argv[1], "conflict");
        sample(1, 0x7f, 0x7f);
        sample(1, 0x7f, 0x7f);
        assert(!preflights && !checks && !surveys && !releases);
    } else if (!strcmp(argv[1], "adsp")) {
        adsp = 1;
        processor_avail_count = 6;
        sample(1, 0x7f, 0x7f);
        assert(!scans && !preflights);
        processor_avail_count = 7;
        allowed = 1;
        for (unsigned i = 0; i < 12; ++i) {
            sample(0, 0, 0);
            assert(scans == i);
            sample(1, i ? 0x7f : 0, i ? 0x7f : 0);
            assert(scans == i + 1);
        }
        sample(1, 0x7f, 0x7f);
        assert(scans == 12 && surveys == 1 && releases == 1);
    } else if (!strcmp(argv[1], "adsp-lost")) {
        adsp = 1;
        allowed = 1;
        sample(1, 0x7f, 0x7f);
        assert(scans == 1 && surveys == 1);
        armcpu_smp_fail[5] = 1;
        sample(0, 0, 0);
        armcpu_smp_fail[5] = 0;
        sample(1, 0x7f, 0x7f);
        assert(scans == 1);
    } else if (!strcmp(argv[1], "poll")) {
        sample(0, 0x7f, 0);
        assert(!preflights);
        sample(1, 0, 0x7f);
        for (unsigned i = 1; i <= 99; ++i) {
            sample(0, 0, 0);
            if (i == 19) assert(checks == 1);
            if (i == 20) assert(checks == 2);
        }
        assert(held && !surveys && checks == 5);
        allowed = 1;
        sample(0, 0, 0);
        assert(surveys == 1 && releases == 1);
        sample(0, 0, 0);
        sample(1, 0x7f, 0x7f);
        assert(surveys == 1 && releases == 1 && checks == 6);
    } else if (!strcmp(argv[1], "lost")) {
        adsp = 1;
        sample(1, 0x7f, 0x7f);
        assert(scans == 1 && held);
        allowed = 1;
        processor_avail_count = 6;
        sample(0, 0, 0);
        assert(!held && releases == 1 && checks == 1);
        processor_avail_count = 7;
        sample(1, 0x7f, 0x7f);
        assert(scans == 1 && !surveys && preflights == 1 && releases == 1);
    } else return 2;
    return 0;
}
