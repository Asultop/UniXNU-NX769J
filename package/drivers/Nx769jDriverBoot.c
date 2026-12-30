// SPDX-License-Identifier: BSD-2-Clause-Patent
// Native XNU lifecycle entry. The legacy fileset hooks remain in their branch.
#include <pexpert/pexpert.h>
#include <kern/clock.h>
#include <mach/mach_time.h>
#include <kern/misc_protos.h>
#include "Nx769jDriverManager.h"
extern const struct nx_driver_definition nx769j_driver_definitions[];
static struct nx_driver_manager manager;
static struct nx_driver_ops adapters[NX_DRIVER_MAX];
extern uint32_t nx769j_resident_driver_pack_mask(void) __attribute__((weak));
void nx769j_console_handoff(void) __attribute__((weak));
void nx769j_console_handoff(void) {}
// Acquire/release publishes the manager only after startup has finished.
// Concurrent/reentrant shutdown must never quiesce a callback still in flight.
enum boot_state { BOOT_NEW, BOOT_STARTING, BOOT_FINISHED, BOOT_STOPPING, BOOT_STOPPED,
                  BOOT_RESETTING, BOOT_PARKED, BOOT_COOLING };
static unsigned state;
#ifdef NX769J_RESIDENT_IO
extern void nx769j_resident_stop(void);
extern bool nx769j_amfi_service_start(void);
extern int nx769j_keystore_publish(void);
extern void nx769j_keys_start(void);
#ifdef NX769J_FAN_AUTO
extern int nx769j_cooling_bind(void);
extern int nx769j_cooling_input_pending(void);
extern void nx769j_fan_cutoff(void);
extern void IOSleep(unsigned milliseconds);
static unsigned cooling_pending;
extern unsigned nx769j_gpu_supply_mv(int);
extern void nx769j_resident_gpu_vote_start(unsigned (*supply_mv)(int));
extern int nx769j_resident_gpu_vote_stop(void);
#endif
#endif
static int profile_equal(const char *a,const char *b) {
    while (*a && *a==*b) { ++a; ++b; }
    return *a==*b;
}
static char profile[32] = "all";
static uint64_t now(void *context) {
    uint64_t ns=0; (void)context;
    absolutetime_to_nanoseconds(mach_absolute_time(),&ns);
    return ns/1000000;
}
static void report(void *context,struct nx_driver_event event) {
    static const char *const stages[]={"probe","power","controller","firmware","protocol","service","ready"};
    (void)context;
    const char *name=manager.definitions && event.module<manager.count ?
        manager.definitions[event.module].name : "invalid";
    printf("NX769J BRINGUP profile=%s module=%s stage=%s outcome=%s ok=%u code=%u\n",
        profile,name,event.stage<NX_DRIVER_STAGES ? stages[event.stage] : "invalid",
        event.result==NX_DRIVER_SKIPPED ? "SKIPPED" : event.result==NX_DRIVER_OK ? "PASS" : "FAIL",
        event.result==NX_DRIVER_OK,event.result);
}
#if defined(NX769J_RESIDENT_IO) && defined(NX769J_FAN_AUTO)
static enum nx_driver_result attach_cooling(uint32_t power, uint64_t deadline) {
    enum nx_driver_result rc = NX_DRIVER_UNBOUND;
    if (power && !(manager.selected & power) && nx769j_cooling_bind() == 1)
        rc = nx_driver_attach(&manager, power, deadline);
    // The attach deadline may have expired after a partial claim.
    // Keep its dependencies pinned and inhibit even a queued fan offer.
    if (rc == NX_DRIVER_DIRTY) nx769j_fan_cutoff();
    printf("NX769J COOLING owner=local code=%u ready=%x dirty=%x charger_owner=0\n",
        rc, manager.ready, manager.dirty);
    if (rc == NX_DRIVER_OK && !manager.dirty && (manager.ready & power))
        nx769j_resident_gpu_vote_start(nx769j_gpu_supply_mv);
    return rc;
}

// Only the key sampler supplies periodic observations. A transition to
// stable input grants one new probe, never ownership. All five stages run
// against fresh hardware. Do not replay the seven ready pack members.
void nx769j_cooling_sample(unsigned n, int stable);
void nx769j_cooling_sample(unsigned n, int stable) {
    static unsigned previous;
    static uint64_t stamp;
    if (!__atomic_load_n(&cooling_pending, __ATOMIC_ACQUIRE) ||
        __atomic_load_n(&state, __ATOMIC_ACQUIRE) != BOOT_FINISHED) return;
    if (!n || !stable) { previous = 0; return; }
    const uint64_t ms = now(0);
    const bool pair = previous && n == previous + 1 && ms > stamp &&
        ms - stamp >= 1000 && ms - stamp <= 6500;
    previous = n;
    stamp = ms;
    if (!pair) return;
    unsigned expected = BOOT_FINISHED;
    if (!__atomic_compare_exchange_n(&state, &expected, BOOT_COOLING, 0,
            __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return;
    if (__atomic_exchange_n(&cooling_pending, 0, __ATOMIC_ACQ_REL) &&
        !manager.dirty && manager.ready == manager.selected && manager.active == manager.ready &&
        nx769j_cooling_input_pending()) {
        uint64_t deadline = ms > UINT64_MAX - 500 ? UINT64_MAX : ms + 500;
        enum nx_driver_result rc = attach_cooling(nx769j_drivers_profile("power"), deadline);
        printf("NX769J COOLING retry n=%u code=%u elapsed_ms=%llu\n",
               n, rc, (unsigned long long)(now(0)-ms));
    }
    __atomic_store_n(&state, BOOT_FINISHED, __ATOMIC_RELEASE);
}
#endif

int nx769j_native_driver_startup(void) {
    uint64_t begin,deadline;
    uint32_t selected;
    enum nx_driver_result result;
    unsigned expected=BOOT_NEW;
    if (!__atomic_compare_exchange_n(&state,&expected,BOOT_STARTING,0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE)) return 0;
    (void)PE_parse_boot_argn("nx769j-bringup",profile,sizeof(profile));
    profile[sizeof(profile)-1]=0;
    if (profile_equal(profile,"pack")) {
        selected=nx769j_resident_driver_pack_mask ? nx769j_resident_driver_pack_mask() : 0;
        if (!selected) {
            printf("NX769J DRIVERPACK profile=pack result=FAIL code=invalid\n");
            __atomic_store_n(&state,BOOT_FINISHED,__ATOMIC_RELEASE);
            return 0;
        }
        printf("NX769J DRIVERPACK profile=pack mask=0x%x\n",selected);
    } else selected=nx769j_drivers_profile(profile);
#ifdef NX769J_RESIDENT_IO
    printf("NX769J AKS service=0x%x\n",nx769j_keystore_publish());
    nx769j_keys_start();
    printf("NX769J AMFI service=%u\n",nx769j_amfi_service_start());
#endif
    begin=now(0); deadline=begin>UINT64_MAX-60000 ? UINT64_MAX : begin+60000;
    result=nx769j_drivers_initialize_native(&manager,adapters,
        (struct nx_driver_environment){now,report,0});
    if (result==NX_DRIVER_OK) result=nx769j_drivers_start(&manager,selected,deadline);
#if defined(NX769J_RESIDENT_IO) && defined(NX769J_FAN_AUTO)
    if (result==NX_DRIVER_OK && profile_equal(profile,"pack")) {
        const uint32_t power=nx769j_drivers_profile("power");
        enum nx_driver_result extension=attach_cooling(power, deadline);
        if (extension==NX_DRIVER_FAILED && !manager.dirty && nx769j_cooling_input_pending()) {
            printf("NX769J COOLING pending input recheck\n");
            __atomic_store_n(&cooling_pending, 1u, __ATOMIC_RELEASE);
        }
        if (extension==NX_DRIVER_DIRTY) result=extension;
    }
#endif
    printf("NX769J BRINGUP profile=%s done result=%s code=%u elapsed_ms=%llu\n",
        profile,result==NX_DRIVER_OK ? "PASS" : "FAIL",result,(unsigned long long)(now(0)-begin));
    __atomic_store_n(&state,BOOT_FINISHED,__ATOMIC_RELEASE);
    // No EDL/reset or host watchdog feeding occurs here. The caller owns
    // that transition and may proceed only if the requested adapters passed.
    return result==NX_DRIVER_OK;
}
static int stop_drivers(int final) {
    uint64_t start=now(0);
    enum nx_driver_result result;
    unsigned expected=BOOT_FINISHED;
    for (;;) {
        if (__atomic_compare_exchange_n(&state,&expected,final ? BOOT_RESETTING : BOOT_STOPPING,
                0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE)) break;
#if defined(NX769J_RESIDENT_IO) && defined(NX769J_FAN_AUTO)
        // Only a normal, sleepable stop may join an in-flight late owner.
        // Quick and panic paths never wait or release its dependencies.
        if (final && expected==BOOT_COOLING && now(0)-start<1000) {
            IOSleep(1);
            expected=BOOT_FINISHED;
            continue;
        }
#endif
        return expected==BOOT_STOPPED || (final && expected==BOOT_PARKED);
    }
#if defined(NX769J_RESIDENT_IO) && defined(NX769J_FAN_AUTO)
    __atomic_store_n(&cooling_pending,0,__ATOMIC_RELEASE);
#endif
    // Invalid selection or failed admission touched no adapter. Initialization
    // may itself have failed, so do not enter the manager without a used token.
    if (!manager.used) {
        __atomic_store_n(&state,BOOT_STOPPED,__ATOMIC_RELEASE);
        return 1;
    }
#if defined(NX769J_RESIDENT_IO) && defined(NX769J_FAN_AUTO)
    // Request the original GMU level before releasing the cooling owner.
    // Always run the remaining shutdown callbacks, even on a lost HFI ACK.
    int vote_stopped=nx769j_resident_gpu_vote_stop();
#endif
    uint64_t deadline=start>UINT64_MAX-5000 ? UINT64_MAX : start+5000;
    uint32_t reset_gpu=final ? nx769j_drivers_profile("gpu") & manager.selected : 0;
    result=reset_gpu ? nx_driver_unwind_mode(&manager,0,deadline,reset_gpu) :
        nx769j_drivers_quiesce(&manager,deadline);
#if defined(NX769J_RESIDENT_IO) && defined(NX769J_FAN_AUTO)
    if (!vote_stopped && result==NX_DRIVER_OK) result=NX_DRIVER_DIRTY;
#endif
#ifdef NX769J_RESIDENT_IO
    if (result==NX_DRIVER_OK) nx769j_resident_stop();
#endif
    printf("NX769J DRIVER quiesce code=%u active=0x%x dirty=0x%x parked=0x%x\n",
           result,manager.active,manager.dirty,manager.parked);
    const unsigned done=manager.parked ? BOOT_PARKED : BOOT_STOPPED;
    __atomic_store_n(&state,result==NX_DRIVER_OK ? done : BOOT_FINISHED,__ATOMIC_RELEASE);
    return result==NX_DRIVER_OK;
}
int nx769j_native_driver_quiesce(void) { return stop_drivers(0); }
#if defined(NX769J_ORDERLY_EDL) && NX769J_ORDERLY_EDL
int nx769j_native_driver_final_stop(void) { return stop_drivers(1); }
int nx769j_driver_resetting(void) { return __atomic_load_n(&state,__ATOMIC_ACQUIRE)==BOOT_RESETTING; }
int nx769j_driver_parked(void) { return __atomic_load_n(&state,__ATOMIC_ACQUIRE)==BOOT_PARKED; }
#endif
