// SPDX-License-Identifier: BSD-2-Clause-Patent
// Single-ring Resident. A masked interrupt is a hint to retire in thread context.
// Do not set g.interrupts. That would defer acquisition on submit and let callers
// sleep to their full deadline even after a lost interrupt.
#if !NX769J_GPU_MAINLINE || !NX769J_GPU_IRQ || !NX769J_RESIDENT_IO || !NX769J_ORDERLY_EDL
#error "The CP route requires the paired Resident CPU and GPU archives"
#endif

#if !defined(NX769J_CP_IRQ_HOST)
#include <machine/machine_routines.h>
#include <kern/sched_prim.h>
#endif
extern "C" int get_preemption_level(void);
extern "C" IOReturn nx769j_gpu_spi_claim(void (*)(void *),uint32_t *,uint64_t *);
extern "C" bool nx769j_gpu_spi_mask(bool);
extern "C" bool nx769j_gpu_spi_here();
extern "C" bool nx769j_gpu_spi_quiet();
namespace nx769j_gpu {
int gmuRead(uint32_t, uint32_t *);
int gpuRead32(void *, uint32_t, uint32_t *);
int gpuWrite32(void *, uint32_t, uint32_t);
}

namespace nx_irq {
enum : unsigned { Off, Armed, Pending, Broken, Closed, Probing, Proved };
enum : unsigned { Config=1, Route, Prime, Delivery, Invalid, ClearFailed, Stale, Recovery, Reset };
enum : unsigned { Mask=0x38, Status=0x201, Clear=0x37, Cp=1u<<20, A750Mask=0x33d283c2 };
static unsigned phase, completed, slices, fallbacks, failure, early;
static bool owned;
static uint32_t epoch, observed;
static thread_call_t work;

static unsigned state() { return __atomic_load_n(&phase,__ATOMIC_ACQUIRE); }
static bool active() {
    const unsigned s=state();
    return (s==Armed || s==Pending) && __atomic_load_n(&completed,__ATOMIC_ACQUIRE) &&
        !nx769j_gpu_admission_closed();
}

// All thread-side state changes and all GPU MMIO are protected by g.lock.
// The handler and its queue are permanent once the route has been claimed.
// A late callback cannot use the GPU, schedule a new pass or change Closed.
static bool stopLocked(unsigned why) {
    if (!owned) return true;
    unsigned prior=__atomic_exchange_n(&phase,unsigned(Closed),__ATOMIC_ACQ_REL);
    const bool masked=nx769j_gpu_spi_mask(true);
    if (prior!=Closed) {
        failure=why;
        IOLockLock(g.wake_lock);
        for (FenceWaiter *w=g.waiters; w; w=w->next) {
            if (!w->armed) continue;
            w->armed=false;
            __atomic_add_fetch(&w->nxGeneration,1u,__ATOMIC_RELEASE);
            thread_wakeup(event_t(w));
        }
        IOLockUnlock(g.wake_lock);
    }
    return masked;
}

static void primary(void *) {
    // ArmCpu owns EOI. Never touch the GPU, wait, allocate or log in this handler.
    const bool masked=nx769j_gpu_spi_mask(true) || nx769j_gpu_spi_mask(true);
    const bool valid=masked && nx769j_gpu_spi_here();
    unsigned expected=Probing;
    if (__atomic_compare_exchange_n(&phase,&expected,unsigned(valid ? Proved : Broken),
                                    false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))return;
    expected=Armed;
    if (__atomic_compare_exchange_n(&phase,&expected,unsigned(valid ? Pending : Broken),
                                    false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))
        (void)thread_call_enter(work);
    else if (expected==Off) __atomic_store_n(&early,1u,__ATOMIC_RELEASE);
}

static bool readyLocked() {
    return !nx769j_gpu_admission_closed() && __atomic_load_n(&g.published,__ATOMIC_ACQUIRE) &&
        g.info && g.info->chip_id==0x43051401 && !g.interrupts && g.wake_by_interrupt &&
        g.wake_lock && g.fence_call && !g.retire_in_flight && g.vm && !g.vm->poisoned() &&
        g.submit && !g.submit->poisoned() && g.submit->defaultVm()==g.vm &&
        g.ring && !g.ring->poisoned() && g.submit->nxSingleRing(g.ring) &&
        !g.submit->hasAnyRetiring();
}
// A750 keeps OOB GPU_SET. Like board recovery, qualify the existing GMU
// window first. These offsets are dwords. No GMU vote or drop-bit write.
enum : unsigned { RouteRb=10, RouterMismatch, WrongCore, NotMasked, InvalidOwner,
    FenceMismatch, BadSource, Denied, PoweredOff, Dropped, WriteFailed, Asserted,
    UnmaskFailed, RemaskFailed, EarlyLevel, LateLevel, ArmFailed, Closing, BusRead, HfiFault, NoProof, BadDelivery, ProbeTimeout };
struct Guard {
    unsigned left, step=0;
    bool fail(unsigned code) { step=code; return false; }
    bool retry(unsigned code) {
        if (!left) return fail(code);
        if (nx769j_gpu_admission_closed()) return fail(Closing);
        --left;
        IODelay(1);
        return true;
    }
    bool access() {
        for (;;) {
            if (nx769j_gpu_admission_closed()) return fail(Closing);
            uint32_t ctrl=0;
            if (nx769j_gpu::gmuRead(0x23b10,&ctrl) || ctrl==~0u) return fail(BusRead);
            if (!ctrl) return true;
            if (!retry(Denied)) return false;
        }
    }
    bool power() {
        uint32_t gx=0, drop=0;
        if (!access()) return false;
        if (nx769j_gpu::gmuRead(0x1f8d0,&gx) || gx==~0u) return fail(BusRead);
        if (gx&3u) return fail(PoweredOff);
        if (nx769j_gpu::gmuRead(0x23b13,&drop) || drop==~0u) return fail(BusRead);
        if (drop&3u) return fail(Dropped);
        return true;
    }
};

#include "Nx769jTb710Irq.inc"

static bool rearmLocked() {
    if (nx769j_gpu_admission_closed()) return false;
    __atomic_store_n(&phase,unsigned(Armed),__ATOMIC_RELEASE);
    // A new handler can win the mask readback. Only a queued, masked callback
    // justifies a disabled readback. No retry may overwrite its mask.
    const bool enabled=nx769j_gpu_spi_mask(false);
    const unsigned s=state();
    return !nx769j_gpu_admission_closed() && ((enabled && s==Armed) || s==Pending);
}

static void completion(thread_call_param_t,thread_call_param_t) {
    bool ran = false;
    IOLockLock(g.lock);
    if (state()==Pending && !nx769j_gpu_admission_closed()) waitRetireIdleLocked();
    uint32_t status=0, done=0;
    Guard guard{3};
    if (state()==Pending) tb710::count(tb710::totals.delivered);
    if (state()==Closed) {
        // The masked route outlives recovery and shutdown.
    } else if (state()!=Pending || !nx769j_gpu_spi_mask(true)) {
        (void)stopLocked(Delivery);
    } else if (!readyLocked() || epoch!=g.submit->recoveryEpoch()) {
        (void)stopLocked(Invalid);
    } else if (!tb710::hfiHealthy()) {
        tb710::count(tb710::totals.faults);
        (void)stopLocked(HfiFault);
    } else if (!tb710::readStatus(status,guard) || status!=Cp) {
        if (!guard.step) tb710::count(tb710::totals.foreign);
        (void)stopLocked(guard.step ? guard.step : Invalid);
    } else if (g.ring->fenceValue(&done) || done<=observed || done>g.ring->lastSubmitted()) {
        // Includes a spurious level, a stale fence and rollover. Fail to polling.
        (void)stopLocked(Stale);
    } else if (!tb710::acknowledge(status,guard)) {
        (void)stopLocked(guard.step ? guard.step : ClearFailed);
    } else {
        observed=done;
        if (!rearmLocked()) {
            (void)stopLocked(Delivery);
        } else {
            __atomic_add_fetch(&completed,1u,__ATOMIC_RELEASE);
            // The existing two-phase pass performs every acquire and publishes
            // only software-complete prefixes. Its in-flight flag protects drain.
            g.submit->checkDisplayWatchLockFree();
            fencePassLocked(false);
            ran = true;
        }
    }
    IOLockUnlock(g.lock);
    // A display callback delivered under g.lock can only arm an unlock
    // watch. Supply the same hint as unlockTimed(), never a fence value.
    if (ran && active()) nx769j_display_progress(0);
}

// Use a real, already completed boot CP timestamp. Do not synthesize a
// pending interrupt or start extra GPU work. The primary must mask it on
// physical CPU0, and ArmCpu must finish EOI before the source is touched.
static bool probeFirstLocked(Guard &guard) {
    if (!ml_get_interrupts_enabled() || ml_at_interrupt_context() ||
        get_preemption_level()!=0 || !nx769j_gpu_spi_quiet())return guard.fail(NoProof);
    __atomic_store_n(&phase,unsigned(Probing),__ATOMIC_RELEASE);
    // The primary may mask before the distributor enable readback returns.
    (void)nx769j_gpu_spi_mask(false);
    const uint64_t start=g.clock.now_us(g.clock.cookie);
    bool seen=false;
    for (unsigned n=0;n<500;++n) {
        const unsigned p=state();
        if (p==Broken || nx769j_gpu_admission_closed())break;
        if (p==Proved && nx769j_gpu_spi_quiet()) {seen=true;break;}
        if (g.clock.now_us(g.clock.cookie)-start>=500)break;
        IODelay(1);
    }
    if (!nx769j_gpu_spi_mask(true))return guard.fail(NotMasked);
    if (state()==Broken)return guard.fail(BadDelivery);
    if (!seen || !nx769j_gpu_spi_quiet())return guard.fail(ProbeTimeout);
    unsigned proved=Proved;
    if (!__atomic_compare_exchange_n(&phase,&proved,unsigned(Off),false,
                                     __ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))return guard.fail(BadDelivery);
    return true;
}


// The idle claim and its clear share one retry budget. The hardware may
// deassert after the first posted read. Only an exact zero permits rearm.
static bool primeLocked(uint32_t rb,uint64_t affinity,Guard &guard) {
    if (!tb710::routeValid(rb)) return guard.fail(RouteRb);
    if (affinity==~0ULL) return guard.fail(RouterMismatch);
    if (affinity!=0) return guard.fail(WrongCore);
    if (!nx769j_gpu_spi_mask(true)) return guard.fail(NotMasked);
    if (!readyLocked() || epoch!=g.submit->recoveryEpoch() || g.submit->outstanding())
        return guard.fail(InvalidOwner);
    uint32_t done=0,status=0;
    if (g.ring->fenceValue(&done) || done!=observed || done!=g.ring->lastSubmitted())
        return guard.fail(FenceMismatch);
    if (!tb710::hfiHealthy()) return guard.fail(HfiFault);
    if (!tb710::readStatus(status,guard)) return false;
    if (status!=Cp || !g.clock.now_us)return guard.fail(NoProof);
    if (!probeFirstLocked(guard))return false;
    if (!readyLocked() || epoch!=g.submit->recoveryEpoch() || g.submit->outstanding() ||
        g.ring->fenceValue(&done) || done!=observed || done!=g.ring->lastSubmitted())
        return guard.fail(FenceMismatch);
    if (!tb710::hfiHealthy())return guard.fail(HfiFault);
    if (!tb710::readStatus(status,guard))return false;
    if (status!=Cp)return guard.fail(NoProof);
    if (!tb710::acknowledge(status,guard))return false;
    if (!guard.power()) return false;
    if (!nx769j_gpu_spi_quiet())return guard.fail(BadDelivery);
    if (!nx769j_gpu_spi_mask(false)) return guard.fail(UnmaskFailed);
    if (!nx769j_gpu_spi_mask(true)) return guard.fail(RemaskFailed);
    if (__atomic_load_n(&early,__ATOMIC_ACQUIRE) || !nx769j_gpu_spi_quiet())return guard.fail(EarlyLevel);
    if (!tb710::readStatus(status,guard)) return false;
    if (status) return guard.fail(LateLevel);
    if (!rearmLocked()) return guard.fail(ArmFailed);
    return true;
}

static void install() {
    unsigned arg=0;
    if (!PE_parse_boot_argn("nx-irq",&arg,sizeof(arg)) || arg!=1 || !g.lock) return;
    IOLockLock(g.lock);
    if (owned || state()!=Off) { IOLockUnlock(g.lock); return; }
    uint32_t status=0, rb=0;
    uint64_t affinity=~0ULL;
    constexpr unsigned budget=12;
    Guard guard{budget};
    if (!readyLocked() || g.submit->outstanding()) {
        failure=Config;
    } else if (!tb710::hfiHealthy()) {
        failure=HfiFault;
    } else if (!tb710::readStatus(status,guard) ||
        g.ring->fenceValue(&observed) || !observed || observed!=g.ring->lastSubmitted() ||
        !(work=thread_call_allocate_with_options(completion,nullptr,THREAD_CALL_PRIORITY_HIGH,
                                                 THREAD_CALL_OPTIONS_ONCE))) {
        failure=Config;
    } else if (!tb710::registerMasked(primary,rb,affinity)) {
        // The line could belong to another driver. Never mask it or clear its source.
        (void)thread_call_free(work);
        work=nullptr;
        failure=Route;
    } else {
        owned=true;
        epoch=g.submit->recoveryEpoch();
        if (!primeLocked(rb,affinity,guard))
            (void)stopLocked(guard.step>=UnmaskFailed && guard.step<=ArmFailed ? Delivery : Prime);
    }
    const unsigned why=failure, s=state();
    IOLockUnlock(g.lock);
    IOLog("NX769J CP IRQ state=%u reason=%u intid=332 rb=%x check=%u retries=%u\n",
          s,why,rb,guard.step,budget-guard.left);
}

// The existing WaitFence loop polls again after each hint or timeout.
static bool pause(FenceWaiter &self,uint64_t began,uint64_t timeout,unsigned &budget,bool &slept) {
    return tb710::wait(self,began,timeout,budget,slept);
}
static void report() {
    if (owned) tb710::report();
    if (owned) printf("NX769J CP IRQ done=%u slices=%u fallback=%u stop=%u\n",
        __atomic_load_n(&completed,__ATOMIC_ACQUIRE),__atomic_load_n(&slices,__ATOMIC_RELAXED),
        __atomic_load_n(&fallbacks,__ATOMIC_RELAXED),failure);
}
} // namespace nx_irq
