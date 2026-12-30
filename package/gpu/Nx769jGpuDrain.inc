// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included after Published in the private 24A446 NativeAdrenoPublish.cpp.
#if !NX769J_RESIDENT_IO || !NX769J_ORDERLY_EDL
#error "GPU parking requires the resident final-reset path"
#endif
extern "C" int nx769j_driver_resetting(void);
extern "C" int nx769j_resident_gpu_drain(uint64_t);
extern "C" bool nx769j_gpu_admission_closed(void);

// Monotonic even after a timeout. A failed drain must never admit a replay.
static unsigned nxGpuClosing;
extern "C" bool nx769j_gpu_admission_closed(void)
{
    return __atomic_load_n(&nxGpuClosing, __ATOMIC_ACQUIRE) != 0;
}

static uint64_t nxGpuNowMs()
{
    uint64_t ns=0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns/1000000;
}

// Called only under the existing submit lock. The board owns one ring.
// Zero means retry outside the lock. Negative results preserve ownership.
static int nxGpuPollIdle(uint32_t &issued, uint32_t &hardware)
{
    if (!g.published || !g.vm || !g.submit || !g.ring || !g.clock.now_us ||
        g.submit->defaultVm()!=g.vm || g.submit->preemption() ||
        g.vm->poisoned() || g.submit->poisoned() || g.ring->poisoned()) return -1;
#if defined(NX769J_GPU_MAINLINE) && NX769J_GPU_MAINLINE
    // Upstream can drop g.lock during the second phase of cache acquisition.
    if (g.retire_in_flight || g.submit->hasAnyRetiring()) return 0;
#endif
    // This is the ordinary non-waiting path. It performs cache acquire and
    // drops each job's references only after its actual CP fence has passed.
    if (g.submit->retireCompleted()!=kIOReturnSuccess) return -2;
    if (g.submit->outstanding()) return 0;
    uint32_t prefix=0, rings[2]={};
    if (!g.submit->fenceProgress(&issued,&prefix,rings)) return -3;
    hardware=rings[0];
    // With no jobs, the computed prefix alone can equal issued even if
    // the hardware word is stale. Independently require that exact word.
    if (!issued || issued!=prefix || issued!=g.ring->lastSubmitted() ||
        hardware!=issued || rings[1]) return -4;
    const IOReturn status=g.ring->idle(&g.clock,0);
    if (status==kIOReturnTimeout) return 0;
    return status==kIOReturnSuccess ? 1 : -5;
}

extern "C" int nx769j_resident_gpu_drain(uint64_t deadline)
{
    if (nx769j_driver_resetting()!=1 || !g.published || !g.lock) return 0;
    __atomic_store_n(&nxGpuClosing,1u,__ATOMIC_RELEASE);
    const uint64_t start=nxGpuNowMs();
    if (deadline>start && deadline-start>500) deadline=start+500;
    uint32_t issued=0, hardware=0;
    int result=0;
    for (unsigned i=0; i<500; ++i) {
        const uint64_t now=nxGpuNowMs();
        if (now<start || now>=deadline || nx769j_driver_resetting()!=1) break;
        // Waiting for this lock also serializes with a submission or a
        // recovery that passed the gate just before shutdown.
        if (IOLockTryLock(g.lock)) {
#if defined(NX769J_GPU_IRQ) && NX769J_GPU_IRQ
            if (!nx_irq::stopLocked(nx_irq::Reset)) result=-6;
            else
#endif
            result=nxGpuPollIdle(issued,hardware);
            IOLockUnlock(g.lock);
            if (result) break;
        }
        IOSleep(1);
    }
#if defined(NX769J_GPU_IRQ) && NX769J_GPU_IRQ
    if (result) nx_irq::report();
#endif
    const uint64_t end=nxGpuNowMs();
    const bool parked=result==1 && end>=start && end<deadline && nx769j_driver_resetting()==1;
    printf("NX769J GPU drain parked=%u result=%d issued=%u hardware=%u elapsed_ms=%llu\n",
        unsigned(parked),result,issued,hardware,(unsigned long long)(end>=start ? end-start : 0));
    return parked ? 1 : 0;
}
