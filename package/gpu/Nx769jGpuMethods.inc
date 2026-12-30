// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included only in the board's private 24A446 NativeAdrenoPublish.cpp.
#include "Nx769jGpuMethods.h"

extern "C" int32_t nx769j_presenter_pid(void);
#ifdef NX769J_PRESENTER_TASK
#if NX769J_PRESENTER_TASK != 1 || !defined(NX769J_RESIDENT_IO) || NX769J_RESIDENT_IO != 1
#error "Task-qualified counters require the Resident presenter"
#endif
extern "C" bool nx769j_is_current_presenter(void);
extern "C" bool nx769j_producer_closed(void);
#endif
extern "C" uint32_t nx769j_ui_trace_active(void);
extern "C" bool nx769j_touch_busy(void);
extern "C" void nx769j_gpu_methods_tick(bool);
#if defined(NX769J_CA_CLOCK) && NX769J_CA_CLOCK
#if !NX769J_CA_MESSAGES || !NX769J_GPU_RUNNABLE
#error "The critical timer observer requires CA windows and runnable accounting"
#endif
extern "C" void nx769j_clock_open(uint64_t, uint32_t);
extern "C" uint64_t nx769j_clock_stop(void);
extern "C" void nx769j_clock_close(uint64_t, uint64_t, uint32_t, uint64_t, uint32_t, uint64_t, uint64_t);
#endif
#if defined(NX769J_CA_MESSAGES) && NX769J_CA_MESSAGES
#if !NX769J_PRESENTER_TASK || !NX769J_GPU_RUNNABLE
#error "IPC window timing requires the Resident presenter and runnable accounting"
#endif
extern "C" void nx769j_ca_open(uint64_t, uint32_t);
extern "C" void nx769j_ca_close(uint64_t, uint32_t, uint64_t);
#endif
extern "C" uint64_t nx769j_last_touch_abs(void);
extern "C" uint64_t thread_get_runtime_self(void);
extern "C" void nx769j_swap_edge(bool, uint32_t, uint64_t);
extern "C" void nx769j_swap_probe(uint32_t, bool);

namespace nx769j_methods {
static Meter meter{};

static bool presenterCall(int32_t pid, int32_t presenter) {
    if (pid <= 0 || pid != presenter) return false;
#ifdef NX769J_PRESENTER_TASK
    return nx769j_is_current_presenter() && !nx769j_producer_closed();
#else
    return true;
#endif
}

#if defined(NX769J_GPU_SYSTEM_SPANS) && NX769J_GPU_SYSTEM_SPANS
static bool spanActive() { return meter.active() != 0; }

// Reuse the upstream large BO trace, outside g.lock. This interval ends
// before unlock and does not include any subsequent descriptor disposal.
static void spanTrace(const NativeAdrenoBoTrace &t, uint64_t dispatched, uint32_t flags) {
    const uint64_t token = meter.active();
    if (!token || t.entered < token) return;
    const int32_t pid = proc_selfpid(), presenter = nx769j_presenter_pid();
    if (pid <= 0 || presenter <= 0 || nx769j_producer_closed()) return;
    const bool compositor = presenterCall(pid,presenter);
    if (!compositor && pid == presenter) return;
    meter.span(token,compositor,{t.entered,dispatched,t.kib,t.flags|flags,t.limit_us,
               t.create_us,t.wire_us,t.clean_us,t.lock_us,t.dispatch_us,t.spans,uint32_t(t.status)});
}
#endif

#if defined(NX769J_BO_PHASES) && NX769J_BO_PHASES
static bool boActive() { return meter.active() && nx769j_bo_walk_mode(); }

static void boTrace(const NativeAdrenoBoTrace &t, uint64_t end, uint32_t queries, uint32_t flags) {
    const uint64_t token = meter.active();
    if (!token || t.entered < token || end < t.entered) return;
    if (!presenterCall(proc_selfpid(),nx769j_presenter_pid())) return;
    meter.allocation(token, {t.entered, microseconds(t.entered,end), t.kib, t.flags | flags,
        t.limit_us, t.create_us, t.wire_us, t.clean_us, t.lock_us, t.dispatch_us, t.discard_us,
        t.spans, queries, uint32_t(t.status)});
}
#endif

// By this point runTimed has dropped g.lock. Do not walk a VM, sample a
// fence, allocate a ring, or print from a submitting thread.
static void completed(uint32_t method, const void *input, size_t bytes,
                      uint64_t entered, const uint64_t *locks, bool failed) {
    const uint64_t token = meter.active();
    if (!token || entered < token || classify(method,false) == Count) return;
    const uint64_t finished = mach_absolute_time();
    const int32_t presenter = nx769j_presenter_pid(), pid = proc_selfpid();
    if (presenter <= 0 || pid <= 0) return;
    const bool compositor = presenterCall(pid,presenter);
#if defined(NX769J_GPU_MAINLINE) && NX769J_GPU_MAINLINE
    // Neither native manifest encoding carries the historical Owned bit.
    // Count both as submits. Slot validation takes place inside the VM.
    const bool conversion = false;
    const uint64_t retire = locks[LockRetire];
#else
    constexpr uint64_t retire = 0;
    uint32_t flags = 0;
    // This diagnostic bit describes the requested wire format only. It is
    // never evidence of validation, completion or ownership of an output.
    static_assert(sizeof(NativeAdrenoAbiSubmit) + sizeof(flags) <= nx769j_access::PacketBytes);
    if (method == nx769j_access::Method && input && bytes == nx769j_access::PacketBytes)
        memcpy(&flags,static_cast<const uint8_t *>(input)+sizeof(NativeAdrenoAbiSubmit),sizeof(flags));
    const bool conversion = (flags & nx769j_access::Owned) != 0;
#endif
#if NX769J_GPU_POLL_BACKOFF
    const uint64_t polls=locks[LockPauses], extended=locks[LockExtended];
#else
    constexpr uint64_t polls=0, extended=0;
#endif
    const FreeClock *bo = nullptr;
#if defined(NX769J_GPU_FREE_TRACE) && NX769J_GPU_FREE_TRACE
    FreeClock detail{};
    // Same PID with a mismatched task is ambiguous. Keep it out of M4.
    if (method == 4 && pid != presenter && !nx769j_producer_closed()) {
        detail = {locks[LockSince],locks[LockReleased],locks[LockFreeBytes],locks[LockFreeMeta],
                  unsigned(locks[LockFreeSource])};
#if defined(NX769J_GPU_FREE_PHASES) && NX769J_GPU_FREE_PHASES
        detail.spans = locks[LockFreeSpans];
        detail.cache = locks[LockFreeCache];
        detail.table = locks[LockFreeTable];
        detail.owner = locks[LockFreeOwner];
#endif
        bo = &detail;
    }
#endif
    meter.note(token,compositor,method,conversion,
               entered,finished,locks[LockWaited],locks[LockHeld],failed,
               microseconds(entered,finished) >= 2000,polls,extended,
               compositor ? thread_tid(current_thread()) : 0,retire,bo);
}
} // namespace nx769j_methods

// The framebuffer calls these outside its lock. Keep the peak only when
// a touch point is recent and the SwapBegin lock did not skew the CPU sample.
extern "C" void nx769j_swap_edge(bool begin, uint32_t swap, uint64_t entered)
{
    using namespace nx769j_methods;
    const uint64_t token = meter.active();
    if (!token) return;
    const uint32_t gesture = nx769j_ui_trace_active();
    if (!gesture || !presenterCall(proc_selfpid(),nx769j_presenter_pid())) return;
    // XNU 12377 thread_get_runtime_self samples recount in absolute ticks.
    // Begin already has the pre-lock timestamp. Only End needs another read.
    const uint64_t before = begin ? entered : mach_absolute_time();
#if defined(NX769J_GPU_RUNNABLE) && NX769J_GPU_RUNNABLE
    Nx769jRunnable run;
#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
    const uint64_t cpu = nx769j_gpu_runtime_self(&run);
#else
    const uint64_t cpu = begin ? nx769j_gpu_runtime_self(&run) : thread_get_runtime_self();
#endif
#else
    const uint64_t cpu = thread_get_runtime_self();
#endif
    const uint64_t now = mach_absolute_time();
    if (now < before) return;
    const uint64_t last = begin ? nx769j_last_touch_abs() : 0;
    const bool recent = last && last <= entered &&
        microseconds(last,entered) <= 16667 && microseconds(entered,now) <= 100;
    meter.edge(token,gesture,begin,swap,begin ? entered : now,
               thread_tid(current_thread()),cpu,recent,now-before
#if defined(NX769J_GPU_RUNNABLE) && NX769J_GPU_RUNNABLE
#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
               , &run
#else
               , begin ? &run : nullptr
#endif
#endif
               );
}

extern "C" void nx769j_swap_probe(uint32_t swap, bool busy)
{
    using namespace nx769j_methods;
    const uint64_t token = meter.active();
#ifdef NX769J_PRESENTER_TASK
    if (!token || !presenterCall(proc_selfpid(),nx769j_presenter_pid())) return;
#endif
    if (token && nx769j_ui_trace_active())
        meter.probe(token,thread_tid(current_thread()),swap,busy);
}

#if defined(NX769J_GPU_CLEAN_TRACE) && NX769J_GPU_CLEAN_TRACE
// May run under the device lock. No waiting, I/O or object lookup.
extern "C" void nx769j_gpu_clean_sample(uint64_t began, uint64_t finished, uint64_t bytes,
                                        unsigned op, unsigned workers, unsigned canceled, bool failed)
{
    nx769j_methods::meter.clean(began,finished,bytes,op,workers,canceled,failed);
}
#endif

#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
extern "C" bool nx769j_producer_snapshot(uint64_t *, uint64_t *, uint64_t *);
extern "C" void nx769j_gpu_job_phase(uint64_t issue, uint64_t submit, uint64_t release, uint64_t cp)
{
    // Already under the serialized retirement path. The caller may be a
    // fence worker. Producer identity was checked at submission and release.
    auto &m = nx769j_methods::meter;
    const uint64_t token = m.active();
    if (!token) return;
    const uint32_t gesture = nx769j_ui_trace_active();
    uint64_t observed, job, total;
    if (gesture && nx769j_producer_snapshot(&observed,&job,&total) && cp <= total)
        m.phase(token,gesture,{job,observed,issue,submit,release,cp});
}

static __attribute__((noinline)) void reportJobPhases(const nx769j_methods::Summary &s)
{
    const auto &batch = *s.phases;
    for (unsigned i = 0; i < batch.count; ++i) {
        const auto &p = batch.rows[i];
        uint64_t ns = 0;
        absolutetime_to_nanoseconds(p.observed,&ns);
        printf("NX769J GJOB id=%u j=%llu t=%llu/%llu/%llu/%llu cp=%llu\n",
               s.gesture,(unsigned long long)p.job,(unsigned long long)p.issueUs,
               (unsigned long long)p.submitUs,(unsigned long long)p.releaseUs,
               (unsigned long long)(ns/1000),(unsigned long long)p.cp);
    }
    if (batch.overflow)
        printf("NX769J GJOB overflow id=%u n=%u\n",s.gesture,batch.overflow);
}
#endif

// One worker samples Goodix's existing busy interval (including its 250 ms
// tail). Only fully contained calls count. Flush outside both owner gates.
extern "C" void nx769j_gpu_methods_tick(bool stopping)
{
    using namespace nx769j_methods;
    const bool busy = !stopping && nx769j_touch_busy();
    const uint32_t id = busy ? nx769j_ui_trace_active() : 0;
    const uint64_t now = mach_absolute_time();
    Summary report;
#if defined(NX769J_CA_MESSAGES) && NX769J_CA_MESSAGES
    // Use the transition actually accepted by the meter. A new scripted
    // window can replace a prior one without an intervening idle tick.
    const uint64_t previous = meter.active();
    const bool finished = meter.poll(now,busy,id,stopping,report);
#if defined(NX769J_CA_CLOCK) && NX769J_CA_CLOCK
    const uint64_t clock = finished && report.gesture ? nx769j_clock_stop() : 0;
#endif
    if (finished && report.gesture) nx769j_ca_close(report.start,report.gesture,now);
#if defined(NX769J_CA_CLOCK) && NX769J_CA_CLOCK
    if (finished && report.gesture) {
        const auto &b = report.role[0].peak;
        RoleRun::Bounds ready{};
        const bool valid = report.roleGap && !report.lostEdges && b.result <= CpuSkew &&
            report.beginRun.split(b.wall, ready);
        nx769j_clock_close(clock,report.start,report.gesture,now,valid ? b.swap : 0,
                          valid ? report.beginRun.terminal : 0,valid ? report.roleGap : 0);
    }
    if (busy && id && now && now != previous && meter.active() == now)
        nx769j_clock_open(now,id);
#endif
    if (busy && id && now && now != previous && meter.active() == now)
        nx769j_ca_open(now,id);
    if (!finished) return;
#else
    if (!meter.poll(now,busy,id,stopping,report)) return;
#endif
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(report.start,&ns);
    const auto windowUs = (unsigned long long)(ns/1000);
    auto us = [](uint64_t t) { return microseconds(0,t); };
    for (unsigned i = 0; i < 2; ++i) {
        const auto &v = report.owner[i];
        if (!v.method && !i) continue;
        printf("NX769J GM id=%u p=%u us=%llu ms=%u s=%u/%u/%u g=%u/%u w=%u/%u m=%u/%u/%u b=%u/%u "
               "l=%u/%u x=%u/%u/%u slow=%u e=%u d=%u\n",
            report.gesture,i,windowUs,microseconds(report.start,now)/1000,
            v.calls[Submit],us(v.elapsed[Submit]),us(v.maxSubmit),v.calls[Conversion],us(v.elapsed[Conversion]),
            v.calls[Wait],us(v.elapsed[Wait]),v.calls[Mapping],us(v.elapsed[Mapping]),us(v.maxMap),
            v.calls[Lifetime],us(v.elapsed[Lifetime]),us(v.waited),us(v.held),
            v.method,us(v.longest),microseconds(report.start,v.finished)/1000,
            v.slow,v.errors,report.dropped);
#if defined(NX769J_GPU_SYSTEM_SPANS) && NX769J_GPU_SYSTEM_SPANS
        const auto &a = report.allocationPeak[i];
        if (report.gesture && a.entered && a.dispatched <= now) {
            uint64_t at = 0;
            absolutetime_to_nanoseconds(a.entered,&at);
            printf("NX769J M2 id=%u p=%u us=%llu dt=%u kib=%u fl=%u t=%u/%u/%u/%u/%u/%u "
                   "sp=%u rc=%x n=%u/%u drop=%u\n",report.gesture,i,
                   (unsigned long long)(at/1000),microseconds(a.entered,a.dispatched),a.kib,
                   a.flags,a.limit,a.create,a.wire,a.clean,a.lock,a.dispatch,a.spans,a.status,
                   report.adoptedSpans[i],report.offered[i],report.dropped);
        }
#endif
#if NX769J_GPU_POLL_BACKOFF
        if (i && report.gesture && v.calls[Wait])
            printf("NX769J GW id=%u waits=%u polls=%llu extended=%llu\n",
                report.gesture,v.calls[Wait],(unsigned long long)v.polls,(unsigned long long)v.extended);
#endif
    }
#if defined(NX769J_BO_PHASES) && NX769J_BO_PHASES
    if (report.measured) {
        const auto &b = report.allocation;
        absolutetime_to_nanoseconds(b.entered,&ns);
        printf("NX769J BO id=%u us=%llu kib=%u dt=%u t=%u/%u/%u/%u/%u/%u/%u "
               "sp=%u q=%u fl=%u rc=%x n=%u/%u\n",
            report.gesture,(unsigned long long)(ns/1000),b.kib,b.us,b.limit,b.create,b.wire,
            b.clean,b.lock,b.dispatch,b.discard,b.spans,b.queries,b.flags,b.status,
            report.adopted,report.measured);
    }
#endif
#if defined(NX769J_GPU_MAINLINE) && NX769J_GPU_MAINLINE
    const auto &f = report.flex;
    // Emit at most one call above a 120 Hz period. Validate before unsigned
    // subtraction and round each field only after the intervals are split.
    if (report.gesture && us(f.elapsed) > 8333 && f.waited <= f.elapsed &&
        f.held <= f.elapsed - f.waited && f.retire <= f.held) {
        absolutetime_to_nanoseconds(f.entered,&ns);
        printf("NX769J M21 id=%u us=%llu dt=%u lock=%u retire=%u dispatch=%u other=%u fail=%u drop=%u\n",
            report.gesture,(unsigned long long)(ns/1000),us(f.elapsed),us(f.waited),us(f.retire),
            us(f.held-f.retire),us(f.elapsed-f.waited-f.held),unsigned(f.failed),report.dropped);
    }
#if defined(NX769J_GPU_FREE_TRACE) && NX769J_GPU_FREE_TRACE
    const auto &b = report.freePeak;
    if (report.gesture && b.entered && b.entered <= now && b.elapsed <= now-b.entered) {
        auto absolute = [](uint64_t t) {
            uint64_t n = 0;
            absolutetime_to_nanoseconds(t,&n);
            return (unsigned long long)(n/1000);
        };
        // Reserve zero for no observed retirement wait, even for a sub-us retry.
        const unsigned retired = us(b.retire);
        printf("NX769J M4 id=%u us=%llu dt=%u take=%llu give=%llu lock=%u retire=%u post=%u "
               "bo=%llu src=%u meta=%llu fail=%u drop=%u\n",
            report.gesture,absolute(b.entered),us(b.elapsed),absolute(b.clock.take),absolute(b.clock.give),
            us(b.waited),b.retire && !retired ? 1u : retired,us(b.post),
            (unsigned long long)b.clock.bytes,b.clock.source,(unsigned long long)b.clock.metadata,
            unsigned(b.failed),report.dropped);
#if defined(NX769J_GPU_FREE_PHASES) && NX769J_GPU_FREE_PHASES
        if (!b.failed && !b.retire && !report.dropped && b.clock.measured())
            printf("NX769J M4P id=%u us=%llu spans=%u cache=%u table=%u owner=%u\n",
                report.gesture,absolute(b.entered),unsigned(b.clock.spans),
                us(b.clock.cache),us(b.clock.table),us(b.clock.owner));
#endif
    }
#endif
#endif
    // One line per observed phase. t sums the valid same-thread subset
    // in ticks before conversion. x identifies the longest observed pair,
    // including pairs where the CPU comparison was unavailable.
    for (unsigned i = 0; report.gesture && i < 2; ++i) {
        const auto &t = report.cpu[i];
        const auto &x = t.peak;
        if (!x.wall) continue;
        const auto &c = t.counts;
        printf("NX769J GCPU id=%u v=1 p=%u us=%llu n=%u/%u/%u/%u/%u/%u "
               "t=%u/%u/%u x=%u/%u/%u/%u/%u drop=%u\n",
            report.gesture,i,windowUs,
            c[CpuValid],c[CpuSkew],c[CpuChanged],c[CpuNoTid],c[CpuBackwards],c[CpuExcess],
            us(t.wall),us(t.low),us(t.high),x.swap,us(x.wall),x.result,us(x.low),us(x.high),
            report.lostEdges);
    }
    // GROLE reuses the four existing edge samples. Both x intervals contain
    // the same End-to-Begin gap g. Neither is runtime for that gap alone.
    for (unsigned i = 0; report.roleGap && i < 2; ++i) {
        const auto &t = report.role[i];
        const auto &x = t.peak;
        const auto &c = t.counts;
        printf("NX769J GROLE id=%u v=1 p=%u us=%llu n=%u/%u/%u/%u/%u/%u "
               "t=%u/%u/%u x=%u/%u/%u/%u/%u g=%u drop=%u\n",
            report.gesture,i,windowUs,
            c[CpuValid],c[CpuSkew],c[CpuChanged],c[CpuNoTid],c[CpuBackwards],c[CpuExcess],
            us(t.wall),us(t.low),us(t.high),x.swap,us(x.wall),x.result,us(x.low),us(x.high),
            us(report.roleGap),report.lostEdges);
    }
#if defined(NX769J_GPU_CLEAN_TRACE) && NX769J_GPU_CLEAN_TRACE
    if (report.gesture) {
        const auto &v = report.clean;
#if defined(NX769J_GPU_CLEAN_GROUPS) && NX769J_GPU_CLEAN_GROUPS
        constexpr unsigned groups=1;
#else
        constexpr unsigned groups=0;
#endif
        printf("NX769J GCLEAN id=%u v=1 mode=%u us=%llu n=%u kib=%llu t=%u/%u "
               "src=%u/%u/%u/%u w=%u/%u/%u/%u cancel=%u/%u/%u err=%u drop=%u\n",
            report.gesture,groups,windowUs,v.reads,(unsigned long long)(v.readBytes>>10),
            us(v.readTicks),us(v.maxTicks),v.sourceReads,v.sourceWrites,v.sourceInvalidates,us(v.sourceTicks),
            v.workers[0],v.workers[1],v.workers[2],v.workers[3],
            v.canceled[0],v.canceled[1],v.canceled[2],v.failed,report.dropped);
#if NX769J_GPU_IMPORT_PHASES
#if defined(NX769J_GPU_CIVAC_GROUPS) && NX769J_GPU_CIVAC_GROUPS
        constexpr unsigned writeGroups=1;
#else
        constexpr unsigned writeGroups=0;
#endif
        for (unsigned p=0; p<2; ++p) {
            const auto &a = v.writes[p];
            printf("NX769J GCIVAC id=%u v=1 mode=%u us=%llu p=%u n=%u kib=%llu t=%u/%u "
                   "src=%u/%u w=%u/%u/%u/%u cancel=%u/%u/%u err=%u drop=%u\n",
                report.gesture,writeGroups,windowUs,p,a.calls,(unsigned long long)(a.bytes>>10),
                us(a.ticks),us(a.peak),a.source,us(a.sourceTicks),
                a.workers[0],a.workers[1],a.workers[2],a.workers[3],
                a.canceled[0],a.canceled[1],a.canceled[2],v.failed,report.dropped);
        }
#endif
    }
#endif
#if defined(NX769J_GPU_RUNNABLE) && NX769J_GPU_RUNNABLE
#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
    // Both rows use the same complete peak as GROLE. Never substitute
    // another pair when one of the callers has no valid comparison.
    for (unsigned i = 0; report.roleGap && !report.lostEdges && i < 2; ++i) {
        RoleRun::Bounds ready;
        const auto &peak = report.role[i].peak;
        const auto &run = i ? report.endRun : report.beginRun;
        if (peak.result > CpuSkew || !run.split(peak.wall,ready)) continue;
        const bool wake = ready.afterWake != UINT64_MAX;
        printf(i ? "NX769J GEND id=%u v=1 us=%llu swap=%u b=%u/%u q=%u/%u sw=%u/%u wake=%u/%u\n"
                 : "NX769J GREADY id=%u v=1 us=%llu swap=%u b=%u/%u q=%u/%u sw=%u/%u wake=%u/%u\n",
               report.gesture,windowUs,peak.swap,us(ready.blockedLow),us(ready.blockedHigh),
               us(ready.queuedLow),us(ready.queuedHigh),ready.switches,ready.migrations,
               unsigned(wake),wake ? us(ready.afterWake) : 0u);
    }
#else
    // At most one extra row per gesture. Require the matching GROLE p=0.
    RoleRun::Bounds ready;
    const auto &bpeak = report.role[0].peak;
    if (report.roleGap && !report.lostEdges && bpeak.result <= CpuSkew &&
        report.beginRun.split(bpeak.wall,ready)) {
        const bool wake = ready.afterWake != UINT64_MAX;
        printf("NX769J GREADY id=%u v=1 us=%llu swap=%u b=%u/%u q=%u/%u sw=%u/%u wake=%u/%u\n",
               report.gesture,windowUs,bpeak.swap,us(ready.blockedLow),us(ready.blockedHigh),
               us(ready.queuedLow),us(ready.queuedHigh),ready.switches,ready.migrations,
               unsigned(wake),wake ? us(ready.afterWake) : 0u);
    }
#endif
#endif
    const auto &p = report.peak;
    if (report.gesture && us(p.elapsed) > 16667) {
        printf("NX769J GAP id=%u swap=%u gap_us=%u cpu_us=%d calls=%u "
               "wait_us=%u obj_us=%u submit_us=%u probe=%u/%u drop=%u\n",
            report.gesture,p.swap,us(p.elapsed),p.same ? int(us(p.cpu)) : -1,p.calls,
            us(p.wait),us(p.objects),us(p.submit),p.busy,p.probes,report.lostEdges);
    }
#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
    if (report.gesture) reportJobPhases(report);
#endif
}
