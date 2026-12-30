// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise the actual pack coordinator with a transient power probe and
// a second thread requesting shutdown while the late owner is entering.
#include "Nx769jDriverManager.h"
#include <assert.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

extern const struct nx_driver_definition nx769j_driver_definitions[];
extern void nx769j_cooling_sample(unsigned, int);
static const char *mode;
static atomic_uint wait_entered, releasing;
static atomic_ullong ticks;
static unsigned binds, probes, claims, votes, stop_votes, stops, releases, ready, seen[7], cutoff;
static bool is(const char *s) { return !strcmp(mode, s); }
uint64_t mach_absolute_time(void) { return atomic_load(&ticks) * 1000000; }
void absolutetime_to_nanoseconds(uint64_t n, uint64_t *ns) { *ns = n; }
void IOSleep(unsigned ms) {
    assert(is("join") && ms == 1);
    atomic_store(&wait_entered, 1);
    sched_yield();
}
int PE_parse_boot_argn(const char *arg, void *out, int bytes) {
    assert(!strcmp(arg, "nx769j-bringup") && bytes >= 5);
    memcpy(out, "pack", 5);
    return 1;
}
uint32_t nx769j_resident_driver_pack_mask(void) { return nx769j_drivers_profile("gpu"); }
bool nx769j_amfi_service_start(void) { return true; }
int nx769j_keystore_publish(void) { return 0; }
void nx769j_keys_start(void) { nx769j_cooling_sample(1, 1); }
int nx769j_cooling_bind(void) { return ++binds != 2 || !is("bind"); }
int nx769j_cooling_input_pending(void) { return !claims && !is("permanent"); }
void nx769j_fan_cutoff(void) { assert(is("late") && claims && !votes && !cutoff++); }
unsigned nx769j_gpu_supply_mv(int peak) { (void)peak; return 3986; }
void nx769j_resident_gpu_vote_start(unsigned (*supply)(int)) {
    assert(ready && !votes && !stop_votes && supply(430) == 3986);
    ++votes;
}
int nx769j_resident_gpu_vote_stop(void) { assert(!stop_votes++); return 1; }
void nx769j_resident_stop(void) { assert(stop_votes && !stops++); }
static int advance(void *context, unsigned stage, uint64_t deadline) {
    unsigned i = (unsigned)(uintptr_t)context;
    assert(!stop_votes && deadline > atomic_load(&ticks));
    if (i < 7) {
        if (stage == NX_DRIVER_READY) assert(!seen[i]++);
        return 1;
    }
    assert(i == 7 && !strcmp(nx769j_driver_definitions[i].name, "power"));
    if (stage == NX_DRIVER_PROBE) {
        if (++probes == 1 || is("again")) return 0;
        assert(probes == 2);
        assert(!nx769j_native_driver_quiesce());
        if (is("join")) {
            atomic_store(&releasing, 1);
            while (!atomic_load(&wait_entered)) sched_yield();
        }
    }
    if (stage == NX_DRIVER_POWER) {
        assert(!claims++);
        if (is("late")) atomic_store(&ticks, deadline);
        return !is("claim");
    }
    if (stage == NX_DRIVER_READY) ++ready;
    return 1;
}
static int retire(void *context, unsigned stage, uint64_t deadline) {
    unsigned i = (unsigned)(uintptr_t)context;
    assert(deadline > atomic_load(&ticks));
    if (i == 7) {
        if (stage != NX_DRIVER_PROBE) ++releases;
        return 1;
    }
    assert(stop_votes && i < 7 && stage == NX_DRIVER_READY);
    return !strcmp(nx769j_driver_definitions[i].name, "gpu") ? NX_DRIVER_PARKED : 1;
}
#define SLOT(n) &(const struct nx_driver_ops){advance,retire,(void *)(uintptr_t)(n)}
const struct nx_driver_ops *const nx769j_native_driver_adapters[] = {
    SLOT(0),SLOT(1),SLOT(2),SLOT(3),SLOT(4),SLOT(5),SLOT(6),SLOT(7),
    SLOT(8),SLOT(9),SLOT(10),SLOT(11),SLOT(12),SLOT(13),SLOT(14),SLOT(15)
};
static void sample(unsigned n, int stable, uint64_t ms) {
    atomic_store(&ticks, ms);
    nx769j_cooling_sample(n, stable);
}
static void *shutdown_thread(void *unused) {
    (void)unused;
    while (!atomic_load(&releasing)) sched_yield();
    assert(nx769j_native_driver_final_stop());
    return NULL;
}
int main(int argc, char **argv) {
    assert(argc == 2);
    mode = argv[1];
    pthread_t thread;
    if (is("join")) assert(!pthread_create(&thread, NULL, shutdown_thread, NULL));
    atomic_store(&ticks, 28896);
    assert(nx769j_native_driver_startup() && probes == 1 && !claims && !votes);
    for (unsigned n = 2; n <= 6; ++n) sample(n, 0, 34110 + (n-2)*5180);
    sample(7, 1, 60019);
    assert(binds == 1 && !votes);
    if (is("stop")) assert(nx769j_native_driver_final_stop());
    if (is("unstable")) {
        sample(8, 0, 65200);
        sample(9, 1, 70388);
        sample(10, 1, 70400);      // too soon
        sample(11, 1, 80900);      // stale
        sample(13, 1, 86000);      // gap
        assert(binds == 1 && !votes);
        sample(14, 1, 91100);
    } else sample(8, 1, 65200);
    if (is("join")) assert(!pthread_join(thread, NULL));
    for (unsigned n = 15; n < 20; ++n) sample(n, 1, 100000 + (n-15)*5200);
    assert(binds == ((is("stop") || is("permanent")) ? 1u : 2u));
    assert(votes == (unsigned)(is("ready") || is("join") || is("unstable")));
    assert(claims == votes + is("claim") + is("late"));
    assert(cutoff == (unsigned)is("late"));
    assert(nx769j_native_driver_final_stop() && stops == 1 && stop_votes == 1);
    assert(releases == claims && nx769j_driver_parked());
    for (unsigned i=0; i<7; ++i) assert(seen[i] == 1);
    return 0;
}
