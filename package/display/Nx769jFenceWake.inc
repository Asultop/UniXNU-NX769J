// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included by LegacyDisplayProbe.cpp inside extern "C". The A750 board
// polls the CP and has no GPU interrupt owner. Signal an IOKit software
// event after the driver unlocks. Only gpuWrote() can accept a fence.
//
// The listener and its source are owned by the display. The single
// process-lifetime lock serializes delivery against unregister/teardown.
// Never sleep on this lock on the GPU path. Losing a hint is safe because
// every wait also has a short timer on the display work loop.
enum NxWakeState : unsigned {
    NxOff, NxAwaitUnlock, NxAwaitFence, NxUnlockPosted, NxFencePosted
};
static IOLock *nxWakeLock;
static unsigned nxWakeState;
static uint32_t nxWakeTarget;
static void (*nxWakeSignal)(void *);
static void *nxWakeContext;

#ifdef NX769J_GOP_MAINLINE
// Current Adreno740 owns the exported watch API. Its retired prefix is
// an additional wake reason. A zero target remains a local unlock wait.
void native_adreno_register_display_wake(void (*)(void *), void *);
void native_adreno_arm_display_watch(uint32_t, uint32_t, uint32_t, bool);
void native_adreno_disarm_display_watch(void);

static void nxRetiredHint(void *context) {
    auto *lock = static_cast<IOLock *>(context);
    if (!lock || !IOLockTryLock(lock)) return;
    if (nxWakeSignal && __atomic_load_n(&nxWakeState, __ATOMIC_RELAXED) == NxAwaitFence) {
        __atomic_store_n(&nxWakeState, unsigned(NxFencePosted), __ATOMIC_RELEASE);
        nxWakeSignal(nxWakeContext);
    }
    IOLockUnlock(lock);
}
#endif

static void nxRegisterDisplayWake(void (*signal)(void *), void *context) {
    IOLock *lock = __atomic_load_n(&nxWakeLock, __ATOMIC_ACQUIRE);
    if (!lock && signal && context) {
        IOLock *fresh = IOLockAlloc();
        if (!fresh) return;
        if (__atomic_compare_exchange_n(&nxWakeLock, &lock, fresh, false,
                                        __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) lock = fresh;
        else IOLockFree(fresh);
    }
    if (!lock) return;
    IOLockLock(lock);
    const bool accepted = (signal && context) || (!signal && context == nxWakeContext);
    if (accepted) {
        __atomic_store_n(&nxWakeState, unsigned(NxOff), __ATOMIC_RELEASE);
        nxWakeSignal = signal;
        nxWakeContext = signal ? context : nullptr;
    }
    IOLockUnlock(lock);
#ifdef NX769J_GOP_MAINLINE
    // Unregistration can wait for an in-flight callback. Never hold
    // its gate while the GPU owner drains it.
    if (accepted) native_adreno_register_display_wake(signal ? nxRetiredHint : nullptr,
                                                     signal ? lock : nullptr);
#endif
}

static void nxArmDisplayWatch(uint32_t target) {
    IOLock *lock = __atomic_load_n(&nxWakeLock, __ATOMIC_ACQUIRE);
    if (!lock) return;
    IOLockLock(lock);
    if (nxWakeSignal) {
        nxWakeTarget = target;
        __atomic_store_n(&nxWakeState, unsigned(target ? NxAwaitFence : NxAwaitUnlock), __ATOMIC_RELEASE);
    }
    IOLockUnlock(lock);
#ifdef NX769J_GOP_MAINLINE
    // Arming can deliver synchronously. Publish our wait state first.
    if (target) native_adreno_arm_display_watch(0, 0, target, false);
    else native_adreno_disarm_display_watch();
#endif
}

static void nxDisarmDisplayWatch(void) {
#ifdef NX769J_GOP_MAINLINE
    native_adreno_disarm_display_watch();
#endif
    IOLock *lock = __atomic_load_n(&nxWakeLock, __ATOMIC_ACQUIRE);
    if (!lock) return;
    IOLockLock(lock);
    __atomic_store_n(&nxWakeState, unsigned(NxOff), __ATOMIC_RELEASE);
    IOLockUnlock(lock);
}

#ifndef NX769J_GOP_MAINLINE
void native_adreno_register_display_wake(void (*signal)(void *), void *context) {
    nxRegisterDisplayWake(signal, context);
}
void native_adreno_arm_display_watch(uint32_t, uint32_t, uint32_t target, bool) {
    nxArmDisplayWatch(target);
}
void native_adreno_disarm_display_watch(void) { nxDisarmDisplayWatch(); }
#endif

// A zero fence is a driver unlock hint for a previously busy query. A
// successful wait on one ring does not establish the global retired prefix.
void nx769j_display_progress(uint32_t fence) {
    unsigned state = __atomic_load_n(&nxWakeState, __ATOMIC_ACQUIRE);
    if (state != NxAwaitUnlock && (!fence || state != NxAwaitFence)) return;
    IOLock *lock = __atomic_load_n(&nxWakeLock, __ATOMIC_ACQUIRE);
    if (!lock || !IOLockTryLock(lock)) return;
    state = __atomic_load_n(&nxWakeState, __ATOMIC_RELAXED);
    if (nxWakeSignal && (state == NxAwaitUnlock ||
        (state == NxAwaitFence && fence && int32_t(fence - nxWakeTarget) >= 0))) {
        __atomic_store_n(&nxWakeState, unsigned(state == NxAwaitUnlock ? NxUnlockPosted : NxFencePosted),
                         __ATOMIC_RELEASE);
        // interruptOccurred only signals the work loop. It never runs a
        // fence query here and cannot outlive synchronous unregistration.
        nxWakeSignal(nxWakeContext);
    }
    IOLockUnlock(lock);
}

// Drop a queued notification if its timer already fired, its request was
// cancelled, or the source has been reassigned to another display.
unsigned nx769j_display_consume(void *context) {
    IOLock *lock = __atomic_load_n(&nxWakeLock, __ATOMIC_ACQUIRE);
    if (!lock) return 0;
    IOLockLock(lock);
    const unsigned state = __atomic_load_n(&nxWakeState, __ATOMIC_RELAXED);
    unsigned consumed = 0;
    if (context == nxWakeContext && (state == NxUnlockPosted || state == NxFencePosted)) {
        consumed = state == NxUnlockPosted ? 1u : 2u;
        __atomic_store_n(&nxWakeState, unsigned(NxOff), __ATOMIC_RELEASE);
    }
    IOLockUnlock(lock);
    return consumed;
}
