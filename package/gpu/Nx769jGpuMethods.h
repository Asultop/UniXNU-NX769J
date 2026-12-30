// SPDX-License-Identifier: BSD-2-Clause-Patent
// Aggregate only completed ABI calls inside one sampled touch window.
#pragma once
#include <stdint.h>
#if defined(NX769J_GPU_RUNNABLE) && NX769J_GPU_RUNNABLE
#include "Nx769jGpuRunnable.h"
#endif

namespace nx769j_methods {
#if (defined(NX769J_GPU_CIVAC_GROUPS) && NX769J_GPU_CIVAC_GROUPS) || (defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES)
#define NX769J_GPU_IMPORT_PHASES 1
#else
#define NX769J_GPU_IMPORT_PHASES 0
#endif
enum Kind : unsigned { Submit, Conversion, Wait, Mapping, Lifetime, Count };

inline Kind classify(unsigned method, bool conversion) {
    switch (method) {
    case 5: return Submit;
#if defined(NX769J_GPU_MAINLINE) && NX769J_GPU_MAINLINE
    case 21: return Submit;
#endif
    case 19: return conversion ? Conversion : Submit;
    case 6: return Wait;
    case 3: case 13: case 14: case 16: return Mapping;
    case 2: case 4: return Lifetime;
    default: return Count; // Includes the presenter's blocking WAIT_SWAP.
    }
}

struct Totals {
    uint64_t elapsed[Count], waited, held, longest, finished, maxSubmit, maxMap;
    uint64_t polls, extended;
    unsigned calls[Count], slow, errors, method;
};

// One adjacent pair of compositor calls. Counters cover completed GPU
// methods on the SwapEnd caller. No thread reference or address is retained.
struct Gap {
    uint64_t elapsed, cpu, wait, objects, submit;
    uint32_t swap, calls, probes, busy;
    bool same;
};

// GCPU v1. Keep these indices stable. The original GAP still reports -1
// for every case except CpuValid. Never export a thread ID.
enum CpuResult : unsigned {
    CpuValid, CpuSkew, CpuChanged, CpuNoTid, CpuBackwards, CpuExcess, CpuResultCount
};

enum class Pair { EndBegin, BeginEnd, BeginBegin, EndEnd };

struct Edge {
    uint64_t at, tid, cpu, skew;
    uint32_t swap;
};

#if defined(NX769J_GPU_RUNNABLE) && NX769J_GPU_RUNNABLE
// Only the worker splits the two roles at the same complete gap. No thread
// or CPU identifier survives in the report. All times stay in absolute ticks.
struct RoleRun {
    Nx769jRunnable first, last;
    uint64_t cpu, inside, outside, terminal;
    struct Bounds {
        uint64_t blockedLow, blockedHigh, queuedLow, queuedHigh, afterWake;
        uint32_t switches, migrations;
    };

    bool split(uint64_t wall, Bounds &out) const {
        if (!wall || wall > terminal || first.blockedBase == UINT64_MAX ||
            last.blockedBase < first.blockedBase || last.blockedBase == UINT64_MAX ||
            last.switches < first.switches || last.migrations < first.migrations) return false;
        const uint64_t blocked = last.blockedBase-first.blockedBase;
        const uint64_t sum = cpu+blocked;
        const uint32_t switches = last.switches-first.switches;
        const uint32_t moves = last.migrations-first.migrations;
        if (sum < cpu || (sum > wall && sum-wall > outside) || moves > switches ||
            (!switches && (blocked || (cpu < wall && wall-cpu > inside)))) return false;
        // Begin reads follow entry. End reads precede return. Apply the
        // inside and outside brackets once to the sum of CPU and blocked.
        auto lo = [&](uint64_t t) { return t > outside ? t-outside : 0; };
        auto hi = [&](uint64_t t) { return t < wall && inside < wall-t ? t+inside : wall; };
        // The last wake can be lost to a preemption. Its age is elapsed wall
        // time since that unblock and includes any CPU work since dispatch.
        const bool wake = switches && blocked && last.lastWake > terminal-wall && last.lastWake <= terminal;
        out = {lo(blocked),hi(blocked),wall-hi(sum),wall-lo(sum),
               wake ? terminal-last.lastWake : UINT64_MAX,switches,moves};
        return true;
    }
};
#endif

struct EdgeTimes {
    uint64_t wall, low, high;
    unsigned counts[CpuResultCount];
    struct {
        uint64_t wall, low, high;
        uint32_t swap;
        unsigned result;
    } peak;

    void add(const Edge &first, const Edge &last, Pair pair, bool peakGap = false) {
        if (last.at <= first.at) return;
        const uint64_t dt = last.at - first.at;
        uint64_t lo = 0, hi = 0;
        unsigned result = CpuValid;
        if (!first.tid || !last.tid) result = CpuNoTid;
        else if (first.tid != last.tid) result = CpuChanged;
        else if (last.cpu < first.cpu) result = CpuBackwards;
        else {
            const uint64_t cpu = last.cpu - first.cpu;
            const uint64_t skew = first.skew + last.skew;
            // Begin samples after its timestamp and End samples before it.
            // Only time outside the interval can inflate the CPU delta.
            const uint64_t outside = pair == Pair::EndBegin ? skew :
                pair == Pair::BeginBegin ? last.skew : pair == Pair::EndEnd ? first.skew : 0;
            if (skew < first.skew || (cpu > dt && cpu - dt > outside)) {
                result = CpuExcess;
            } else {
                const uint64_t inside = skew - outside;
                if (cpu > dt) result = CpuSkew;
                lo = cpu > outside ? cpu - outside : 0;
                hi = cpu < dt && inside < dt - cpu ? cpu + inside : dt;
                wall += dt;
                low += lo;
                high += hi;
            }
        }
        ++counts[result];
        const bool role = pair == Pair::BeginBegin || pair == Pair::EndEnd;
        if (role ? peakGap : dt > peak.wall) peak = {dt, lo, hi, last.swap, result};
    }
};

struct FreeClock {
    uint64_t take, give, bytes, metadata;
    unsigned source;
#if defined(NX769J_GPU_FREE_PHASES) && NX769J_GPU_FREE_PHASES
    uint64_t spans=0, cache=0, table=0, owner=0;
    bool measured() const {
        if (source != 1 || !metadata || !spans || spans > bytes/4096 || spans > UINT32_MAX ||
            !cache || !table || !owner || give < take) return false;
        const uint64_t elapsed = give-take;
        return cache <= elapsed && table <= elapsed-cache && owner <= elapsed-cache-table;
    }
#endif
};

#if defined(NX769J_BO_PHASES) && NX769J_BO_PHASES
// One completed compositor allocation. No descriptor or address escapes.
struct Allocation {
    uint64_t entered;
    uint32_t us, kib, flags, limit, create, wire, clean, lock, dispatch, discard, spans, queries, status;
};
#endif

#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
struct JobPhase {
    uint64_t job, observed, issueUs, submitUs, releaseUs, cp;
};

// Keep storage in the static meter, off the callback and worker stacks.
// Only the policy worker can detach a completed window or reuse its bank.
struct PhaseBatch {
    JobPhase rows[96];
    unsigned count, overflow;
};
#endif

struct Summary {
#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
    const PhaseBatch *phases;
#endif
#if defined(NX769J_GPU_CLEAN_TRACE) && NX769J_GPU_CLEAN_TRACE
    struct {
        uint64_t readTicks, readBytes, maxTicks, sourceTicks;
        uint32_t reads, sourceReads, sourceWrites, sourceInvalidates;
        uint32_t workers[4], canceled[3], failed;
#if NX769J_GPU_IMPORT_PHASES
        struct {
            uint64_t ticks, bytes, peak, sourceTicks;
            uint32_t calls, source, workers[4], canceled[3];
        } writes[2];
#endif
    } clean;
#endif
    Totals owner[2];
    Gap peak;
    EdgeTimes cpu[2]; // Successful End to recent Begin, then recent Begin to successful End.
    EdgeTimes role[2]; // Begin to Begin and End to End for the same completed pairs.
    uint64_t roleGap;
#if defined(NX769J_GPU_RUNNABLE) && NX769J_GPU_RUNNABLE
    RoleRun beginRun;
#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
    RoleRun endRun;
#endif
#endif
#if defined(NX769J_GPU_SYSTEM_SPANS) && NX769J_GPU_SYSTEM_SPANS
    struct SpanSample {
        uint64_t entered, dispatched;
        uint32_t kib, flags, limit, create, wire, clean, lock, dispatch, spans, status;
    } allocationPeak[2];
    uint32_t offered[2], adoptedSpans[2];
#endif
#if defined(NX769J_GPU_MAINLINE) && NX769J_GPU_MAINLINE
    // The legacy GM lock span includes time asleep in waitRetireIdleLocked.
    // Keep this individual call in ticks until the worker reports it.
    struct {
        uint64_t entered, elapsed, waited, held, retire;
        bool failed;
    } flex;
#if defined(NX769J_GPU_FREE_TRACE) && NX769J_GPU_FREE_TRACE
    struct {
        FreeClock clock;
        uint64_t entered, elapsed, waited, retire, post;
        bool failed;
    } freePeak;
#endif
#endif
    uint64_t start;
    uint32_t gesture, dropped, lostEdges;
#if defined(NX769J_BO_PHASES) && NX769J_BO_PHASES
    Allocation allocation;
    uint32_t measured, adopted;
#endif
};

// The GPU policy worker is the only window owner. GPU clients make one
// try after releasing their submission lock. No writer waits on telemetry.
class Meter {
    uint64_t opened;
    uint32_t gate, dropped, lostEdges;
    Summary window;
#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
    PhaseBatch banks[2];
    unsigned writing;
#endif
    Gap current;
    Edge ended, begun, previousBegin, previousEnd;
#if defined(NX769J_GPU_RUNNABLE) && NX769J_GPU_RUNNABLE
    Nx769jRunnable beginRun, priorRun;
#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
    Nx769jRunnable priorEndRun;
#endif
#endif

    bool claim() {
        unsigned free = 0;
        return __atomic_compare_exchange_n(&gate,&free,1u,false,__ATOMIC_ACQUIRE,__ATOMIC_RELAXED);
    }
    void release() { __atomic_store_n(&gate,0u,__ATOMIC_RELEASE); }
public:
    uint64_t active() const { return __atomic_load_n(&opened,__ATOMIC_ACQUIRE); }

#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
    void phase(uint64_t token, uint32_t gesture, const JobPhase &p) {
        if (!token || !gesture || p.observed < token || !p.job || !p.cp ||
            !p.issueUs || p.issueUs > p.submitUs || p.submitUs > p.releaseUs) return;
        // A busy meter simply leaves a hole. The reader requires the exact
        // producer sequence, observation and tick delta for each interval.
        if (!claim()) return;
        if (active() == token && window.gesture == gesture) {
            auto &batch = banks[writing];
            if (batch.count == sizeof(batch.rows)/sizeof(batch.rows[0])) ++batch.overflow;
            else batch.rows[batch.count++] = p;
        }
        release();
    }
#endif

#if defined(NX769J_GPU_CLEAN_TRACE) && NX769J_GPU_CLEAN_TRACE
    // All clients, physical batches of at least 2 MiB. A matching size
    // alone does not identify a particular IOSurface or command buffer.
    void clean(uint64_t began, uint64_t endedAt, uint64_t bytes, unsigned op,
               unsigned workers, unsigned canceled, bool failed) {
        const auto token = active();
        if (!token || began < token || endedAt < began || bytes < 2u*1024u*1024u ||
            op > (NX769J_GPU_IMPORT_PHASES ? 4u : 2u) || workers > 3 || canceled >= (1u << workers)) return;
        if (!claim()) {
            __atomic_fetch_add(&dropped,1u,__ATOMIC_RELAXED);
            return;
        }
        if (active() == token && window.gesture) {
            auto &v = window.clean;
            const bool source = bytes == 8960ull*2480;
            if (failed) ++v.failed;
            else if (op == 0) {
                const uint64_t elapsed = endedAt-began;
                ++v.reads;
                v.readBytes += bytes;
                v.readTicks += elapsed;
                if (elapsed > v.maxTicks) v.maxTicks = elapsed;
                if (source) { ++v.sourceReads; v.sourceTicks += elapsed; }
                ++v.workers[workers];
                for (unsigned i = 0; i < workers; ++i)
                    if (canceled & (1u << i)) ++v.canceled[i];
#if NX769J_GPU_IMPORT_PHASES
            } else if (op == 3 || op == 4) {
                // CVAC and IVAC keep tags 0 and 2. Tagged CIVAC remains
                // in the original size-only counter along with other CIVAC.
                auto &a = v.writes[op-3];
                const uint64_t elapsed = endedAt-began;
                ++a.calls;
                a.bytes += bytes;
                a.ticks += elapsed;
                if (elapsed > a.peak) a.peak = elapsed;
                if (source) { ++a.source; a.sourceTicks += elapsed; ++v.sourceWrites; }
                ++a.workers[workers];
                for (unsigned i = 0; i < workers; ++i)
                    if (canceled & (1u << i)) ++a.canceled[i];
#endif
            } else if (source && op == 1) ++v.sourceWrites;
            else if (source) ++v.sourceInvalidates;
        }
        release();
    }
#endif

#if defined(NX769J_GPU_SYSTEM_SPANS) && NX769J_GPU_SYSTEM_SPANS
    void span(uint64_t token, bool presenter, const Summary::SpanSample &a) {
        if (!token || a.entered < token || a.dispatched < a.entered || a.kib < 256) return;
        if (!claim()) {
            __atomic_fetch_add(&dropped,1u,__ATOMIC_RELAXED);
            return;
        }
        if (active() == token && window.gesture) {
            const unsigned i = unsigned(presenter);
            ++window.offered[i];
            if ((a.flags & 64u) && !a.status) ++window.adoptedSpans[i];
            auto &peak = window.allocationPeak[i];
            if (!peak.entered || a.dispatched-a.entered > peak.dispatched-peak.entered) peak = a;
        }
        release();
    }
#endif

#if defined(NX769J_BO_PHASES) && NX769J_BO_PHASES
    void allocation(uint64_t token, const Allocation &item) {
        if (!token || item.entered < token || !claim()) return;
        if (active() == token) {
            ++window.measured;
            if (item.flags & 32u) ++window.adopted;
            if (!window.allocation.entered || item.us > window.allocation.us)
                window.allocation = item;
        }
        release();
    }
#endif

    void note(uint64_t token, bool presenter, unsigned method, bool conversion,
              uint64_t entered, uint64_t finished, uint64_t waited, uint64_t held,
              bool failed, bool slow, uint64_t polls=0, uint64_t extended=0, uint64_t tid=0,
              uint64_t retire=0, const FreeClock *bo=nullptr) {
        const Kind kind = classify(method,conversion);
        if (kind == Count || !token || entered < token || finished < entered) return;
        if (!claim()) {
            __atomic_fetch_add(&dropped,1u,__ATOMIC_RELAXED);
            return;
        }
        if (active() == token) {
            auto &v = window.owner[unsigned(presenter)];
            const uint64_t ticks = finished - entered;
#if defined(NX769J_GPU_MAINLINE) && NX769J_GPU_MAINLINE
            if (presenter && method == 21 && ticks > window.flex.elapsed)
                window.flex = {entered, ticks, waited, held, retire, failed};
#if defined(NX769J_GPU_FREE_TRACE) && NX769J_GPU_FREE_TRACE
            // BoFree takes one timed lock. Retire sleep can still release it.
            if (window.gesture && !presenter && method == 4 && bo &&
                bo->take >= entered && bo->give >= bo->take && finished >= bo->give &&
                waited <= bo->take-entered && held == bo->give-bo->take && retire <= held &&
                (!window.freePeak.entered || ticks > window.freePeak.elapsed))
                window.freePeak = {*bo, entered, ticks, waited, retire, finished-bo->give, failed};
#endif
#else
            (void)retire;
#endif
            (void)bo;
            if (presenter && ended.at && entered >= ended.at && tid && tid == ended.tid) {
                ++current.calls;
                if (kind == Wait) current.wait += ticks;
                else if (kind == Mapping || kind == Lifetime) current.objects += ticks;
                else current.submit += ticks;
            }
            ++v.calls[kind];
            v.elapsed[kind] += ticks;
            if (kind == Wait) {
                v.polls += polls;
                v.extended += extended;
            }
            if (kind == Submit && ticks > v.maxSubmit) v.maxSubmit = ticks;
            if (kind == Mapping && ticks > v.maxMap) v.maxMap = ticks;
            v.waited += waited;
            v.held += held;
            v.slow += slow;
            v.errors += failed;
            if (!v.method || ticks > v.longest) {
                v.method = method;
                v.longest = ticks;
                v.finished = finished;
            }
        }
        release();
    }

    void edge(uint64_t token, uint32_t gesture, bool begin, uint32_t swap,
              uint64_t now, uint64_t tid, uint64_t cpu, bool recent, uint64_t skew
#if defined(NX769J_GPU_RUNNABLE) && NX769J_GPU_RUNNABLE
              , const Nx769jRunnable *run = nullptr
#endif
              ) {
        if (!claim()) {
            __atomic_fetch_add(&lostEdges,1u,__ATOMIC_RELAXED);
            return;
        }
        if (token && active() == token && gesture && gesture == window.gesture && now >= token) {
            const Edge edge{now, tid, cpu, skew, swap};
            if (!begin) {
                if (begun.at && swap == begun.swap && now > begun.at) {
                    window.cpu[1].add(begun,edge,Pair::BeginEnd);
                    // Require B1 < E1 < B2 < E2, two recent Begins and consecutive
                    // swaps. Keep both caller bounds for the same longest inner gap.
                    if (previousBegin.at && previousEnd.at) {
                        const uint64_t gap = begun.at - previousEnd.at;
                        const bool peak = gap > window.roleGap;
                        if (peak) window.roleGap = gap;
                        window.role[0].add(previousBegin,begun,Pair::BeginBegin,peak);
                        window.role[1].add(previousEnd,edge,Pair::EndEnd,peak);
#if defined(NX769J_GPU_RUNNABLE) && NX769J_GPU_RUNNABLE
                        if (peak && window.role[0].peak.result <= CpuSkew)
                            window.beginRun = {priorRun,beginRun,begun.cpu-previousBegin.cpu,
                                               previousBegin.skew,begun.skew,begun.at};
#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
                        // The first End sample is outside the pair. The last
                        // End sample omits part of the interval under study.
                        if (peak && window.role[1].peak.result <= CpuSkew)
                            window.endRun = run ? RoleRun{priorEndRun,*run,cpu-previousEnd.cpu,
                                                        edge.skew,previousEnd.skew,edge.at} : RoleRun{};
#endif
#endif
                    }
                    previousBegin = begun;
                } else previousBegin = {};
                begun = {};
                current = {};
                current.swap = swap + 1u;
                ended = edge;
#if defined(NX769J_GPU_RUNNABLE) && NX769J_GPU_RUNNABLE && defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
                priorEndRun = run ? *run : Nx769jRunnable{UINT64_MAX,0,0,0};
#endif
            } else {
                if (ended.at && recent && swap == current.swap && now > ended.at) {
                    previousEnd = ended;
                    window.cpu[0].add(ended,edge,Pair::EndBegin);
                    if (now - ended.at > window.peak.elapsed) {
                        current.elapsed = now - ended.at;
                        current.same = window.cpu[0].peak.result == CpuValid;
                        if (current.same) current.cpu = cpu - ended.cpu;
                        window.peak = current;
                    }
                } else previousEnd = {};
#if defined(NX769J_GPU_RUNNABLE) && NX769J_GPU_RUNNABLE
                priorRun = beginRun;
                beginRun = recent && run ? *run : Nx769jRunnable{UINT64_MAX,0,0,0};
#endif
                ended = {};
                begun = recent ? edge : Edge{};
            }
        }
        release();
    }

    void probe(uint64_t token, uint64_t tid, uint32_t swap, bool busy) {
        if (!claim()) {
            __atomic_fetch_add(&lostEdges,1u,__ATOMIC_RELAXED);
            return;
        }
        if (token && active() == token && ended.at && tid && tid == ended.tid &&
            (!swap || swap + 1u == current.swap)) {
            ++current.probes;
            current.busy += busy;
        }
        release();
    }

    // A missed poll can be retried on the next worker iteration. A stale
    // client finishing after a window change cannot enter the new window.
    bool poll(uint64_t now, bool busy, uint32_t gesture, bool stopping, Summary &out) {
        if (stopping) {
            __atomic_store_n(&opened,0ull,__ATOMIC_RELEASE);
            busy = false;
        }
        if (!now || (!busy && !window.start) ||
            (busy && window.start && (!gesture || window.gesture == gesture)) || !claim()) return false;
        const bool finished = window.start != 0;
        if (finished) {
            __atomic_store_n(&opened,0ull,__ATOMIC_RELEASE);
            out = window;
#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
            out.phases = &banks[writing];
            writing ^= 1;
            banks[writing].count = banks[writing].overflow = 0;
#endif
            out.dropped = __atomic_exchange_n(&dropped,0u,__ATOMIC_RELAXED);
            out.lostEdges = __atomic_exchange_n(&lostEdges,0u,__ATOMIC_RELAXED);
            ended = {};
            begun = {};
            previousBegin = {};
            previousEnd = {};
#if defined(NX769J_GPU_RUNNABLE) && NX769J_GPU_RUNNABLE
            beginRun = priorRun = {};
#if defined(NX769J_GPU_JOB_PHASES) && NX769J_GPU_JOB_PHASES
            priorEndRun = {};
#endif
#endif
            window = {};
        }
        if (busy) {
            window.gesture = gesture;
            window.start = now;
            __atomic_store_n(&opened,now,__ATOMIC_RELEASE);
        }
        release();
        return finished;
    }
};
} // namespace nx769j_methods
