// SPDX-License-Identifier: BSD-2-Clause-Patent
// 24A446 IOSurfaceRoot user clients. One included implementation per board.
// The Mach right owns a token, never a SweetSurface. Holders import only
// through their own IPC namespace. The mapped page contains no pointers.
class Nx769jSurfaceEvent : public OSObject {
    OSDeclareDefaultStructors(Nx769jSurfaceEvent);
public:
    IOBufferMemoryDescriptor *page = nullptr;
    uint64_t *word = nullptr;
    uint64_t id = 0;
    uint64_t creator = 0;
    bool init() APPLE_KEXT_OVERRIDE { return OSObject::init(); }
    void free() APPLE_KEXT_OVERRIDE;
};
OSDefineMetaClassAndStructors(Nx769jSurfaceEvent, OSObject);

namespace nx_events {
using Event = Nx769jSurfaceEvent;
using Send = IOReturn (*)(OSAsyncReference64, io_user_reference_t *);
constexpr unsigned eventLimit = 256, eventPerClient = 64;
constexpr unsigned viewLimit = 512, viewPerClient = 128;
constexpr unsigned listenerLimit = 128, listenerPerClient = 16;
constexpr unsigned watchLimit = 256, watchPerClient = 64;
constexpr unsigned waitLimit = 64, waitPerClient = 16;
constexpr unsigned sendLimit = 64;
constexpr unsigned retryLimit = 7; // 1, 2, 4, 8, 16, 32, 64 ms

// The event lock covers all tables. No allocation, object destruction,
// message send or IPC right operation occurs under this lock.
static IOLock *gate;
static uint64_t sequence;
static unsigned sleeping, sending, pending;
struct Sleeper {
    uint64_t owner;
    Event *event; // borrowed under gate from wait()'s retained token
};
static Sleeper sleepers[waitLimit];
static thread_call_t worker; // same kernel lifetime as gate
static uint64_t armed;
static unsigned cursor;
static uint64_t retried, exhausted;
static void service(thread_call_param_t, thread_call_param_t);
static Event *tokens[eventLimit]; // weak, removed in free() before destruction
struct View {
    uint64_t owner;
    Event *event;                 // weak under gate
    IOMemoryMap *map;             // retained
};
struct Listener {
    uint64_t owner, key;
    OSAsyncReference64 ref;       // exactly one successful async method
    unsigned pins;
    bool retired, closing;
};
struct Watch {
    Event *event;                 // retained until sent or cancelled
    Listener *listener;          // stable table slot, cleared on removal
    io_user_reference_t args[3]; // block token, event token, requested value
    Send send;
    unsigned retries;
    uint64_t due; // zero until the threshold is reached
};
static View views[viewLimit];
static Listener listeners[listenerLimit];
static Watch watches[watchLimit];

static IOReturn report(unsigned op, IOReturn status)
{
    static uint32_t seen;
    // Zero is internal delivery, not a user selector.
    const unsigned index = !op ? 8 : (op >= 36 ? op - 36 : op);
    const unsigned bit = 1u << (index + (status ? 12u : 0u));
    if (!(__atomic_fetch_or(&seen, bit, __ATOMIC_RELAXED) & bit)) {
        if (op) IOLog("NX769J EVENT op=%u status=0x%x\n", op, unsigned(status));
        else IOLog("NX769J EVENT delivery status=0x%x\n", unsigned(status));
    }
    return status;
}

static bool initialize()
{
    if (__atomic_load_n(&gate, __ATOMIC_ACQUIRE)) return true;
    auto *candidate = IOLockAlloc();
    if (!candidate) return false;
    IOLock *empty = nullptr;
    if (!__atomic_compare_exchange_n(&gate, &empty, candidate, false,
                                     __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        IOLockFree(candidate);
    return true;
}

// Defer allocation until a client needs a listener. Only a published,
// kernel-lifetime call can be armed. A losing allocation was never queued.
static bool ensureWorker()
{
    if (__atomic_load_n(&worker, __ATOMIC_ACQUIRE)) return true;
    auto candidate = thread_call_allocate_with_options(service, nullptr,
        THREAD_CALL_PRIORITY_USER, THREAD_CALL_OPTIONS_ONCE);
    if (!candidate) return false;
    thread_call_t empty = nullptr;
    if (!__atomic_compare_exchange_n(&worker, &empty, candidate, false,
                                     __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        thread_call_free(candidate);
    return true;
}

// Gate held. Cancellation is nonblocking. A callback already running must
// always recheck the live table. When full, the first sender to finish will
// arm the work again. No further signal is needed.
static void schedule()
{
    uint64_t earliest = 0;
    if (pending && sending < sendLimit) {
        for (const auto &w : watches)
            if (w.due && !w.listener->closing && (!earliest || w.due < earliest)) earliest = w.due;
    }
    if (earliest == armed) return;
    const auto call = __atomic_load_n(&worker, __ATOMIC_ACQUIRE);
    armed = earliest;
    if (armed) thread_call_enter_delayed(call, armed);
    else thread_call_cancel(call);
}

static bool nameValid(uint64_t p)
{
    return p && p < UINT32_MAX;
}

static Event *copyEvent(task_t task, uint64_t port)
{
    if (!nameValid(port) || task != current_task()) return nullptr;
    OSObject *object = nullptr;
    if (IOUserClient::copyObjectForPortNameInTask(task, mach_port_name_t(port), &object))
        return nullptr;
    Event *event = OSDynamicCast(Nx769jSurfaceEvent, object);
    if (!event) OSSafeReleaseNULL(object);
    return event;
}

static void dropViews(uint64_t owner, Event *event)
{
    // Exactly one of owner or event is supplied. Close and token death
    // compete for ownership of each map under the same lock.
    unsigned i = 0;
    while (i != viewLimit) {
        IOMemoryMap *drop = nullptr;
        IOLockLock(gate);
        while (i < viewLimit) {
            auto &v = views[i++];
            if (v.map && (owner ? v.owner == owner : v.event == event)) {
                drop = v.map;
                v = {};
                break;
            }
        }
        IOLockUnlock(gate);
        if (drop) drop->release();
    }
}

static void unpublish(Event *event)
{
    IOLockLock(gate);
    for (auto &token : tokens)
        if (token == event) { token = nullptr; break; }
    IOLockUnlock(gate);
    dropViews(0, event);
}

static Listener *lookup(uint64_t owner, uint64_t key)
{
    for (auto &entry : listeners)
        if (entry.owner == owner && entry.key == key && !entry.retired && !entry.closing) return &entry;
    return nullptr;
}

static IOReturn retire(uint64_t owner, uint64_t key, bool all)
{
    // At most watchPerClient slots belong to one owner. A claimed send
    // pins its reference until it finishes. Unclaimed requests are cancelled.
    Event *drop[watchPerClient];
    unsigned count = 0;
    OSAsyncReference64 ref = {};
    IOLockLock(gate);
    Listener *found = nullptr;
    for (auto &entry : listeners) {
        if (entry.owner == owner && !entry.retired && (all || entry.key == key)) {
            found = &entry;
            break;
        }
    }
    if (found) {
        found->retired = true;
        for (auto &w : watches) {
            if (w.listener == found) {
                drop[count++] = w.event;
                --pending;
                w = {};
            }
        }
        if (!found->pins) {
            memcpy(ref, found->ref, sizeof(ref));
            *found = {};
        }
        schedule();
    }
    IOLockUnlock(gate);
    if (ref[0]) IOUserClient::releaseAsyncReference64(ref);
    for (unsigned i = 0; i < count; ++i) drop[i]->release();
    return found ? kIOReturnSuccess : kIOReturnNotFound;
}

// Gate held. A watch moves from pending to one sender without changing
// the sum of pending and active slots or the per-client quota.
static bool claimWatch(Watch &w, Watch &job)
{
    if (!w.event || w.listener->closing || w.listener->retired || sending >= sendLimit)
        return false;
    job = w;
    w = {};
    --pending;
    ++sending;
    ++job.listener->pins;
    return true;
}

// The transport may annotate its local reference. A claimed callback
// pins the wake right while sending outside the gate. A null event
// identifies selector 39's immediate path: the caller owns error cleanup.
static IOReturn deliver(Watch job)
{
    auto *l = job.listener;
    OSAsyncReference64 ref;
    memcpy(ref, l->ref, sizeof(ref));
    const IOReturn status = job.send(ref, job.args);
    bool terminal = false;
    IOLockLock(gate);
    --sending;
    if (job.event && status == MACH_SEND_TIMED_OUT && !l->retired && !l->closing) {
        // Only a definite queue timeout can be retried. A pending slot
        // is available because this job was counted against watchLimit.
        if (job.retries < retryLimit) {
            clock_interval_to_deadline(1u << job.retries, kMillisecondScale, &job.due);
            ++job.retries;
            for (auto &w : watches) if (!w.event) {
                w = job;
                job.event = nullptr; // transfer the existing retain
                ++pending;
                ++retried;
                break;
            }
        }
        if (job.event) { ++exhausted; terminal = true; }
    }
    const bool release = !--l->pins && l->retired;
    if (release) {
        memcpy(ref, l->ref, sizeof(ref));
        *l = {};
    }
    schedule();
    IOLockUnlock(gate);
    if (release) IOUserClient::releaseAsyncReference64(ref);
    if (job.event) job.event->release();
    if (terminal) {
        static unsigned reports;
        if (__atomic_fetch_add(&reports, 1u, __ATOMIC_RELAXED) < 4)
            IOLog("NX769J EVENT notification retries exhausted\n");
    }
    return report(0, status);
}

// A single work item consumes at most one ready watch per invocation.
// The completion schedules the next deadline. Rotate across equal targets.
static void service(thread_call_param_t, thread_call_param_t)
{
    Watch job = {};
    IOLockLock(gate);
    armed = 0;
    const uint64_t now = mach_absolute_time();
    for (unsigned i = 0; i < watchLimit && sending < sendLimit; ++i) {
        const unsigned j = (cursor + i) % watchLimit;
        auto &w = watches[j];
        if (w.due && w.due <= now && claimWatch(w, job)) {
            cursor = (j + 1) % watchLimit;
            break;
        }
    }
    if (!job.event) schedule();
    IOLockUnlock(gate);
    if (job.event) deliver(job);
}

struct Client {
    task_t task = nullptr;
    uint64_t owner = 0;
    unsigned waiters = 0;
    bool closed = false; // gate

    bool open(task_t t)
    {
        if (!t || owner || !initialize()) return false;
        IOLockLock(gate);
        if (sequence != UINT64_MAX) {
            owner = ++sequence;
            task = t;
        }
        IOLockUnlock(gate);
        return owner != 0;
    }

    bool authorized() const
    {
        return owner && current_task() == task;
    }

    void close()
    {
        if (!owner) return;
        IOLockLock(gate);
        if (closed) { IOLockUnlock(gate); return; }
        closed = true;
        for (auto &l : listeners) if (l.owner == owner) l.closing = true;
        // A signal or close need only wake the affected event addresses.
        // A different client waiting on that event rechecks its own state.
        if (waiters) {
            Event *woken[waitPerClient];
            unsigned count = 0;
            for (auto &s : sleepers) if (s.owner == owner) {
                unsigned i = 0;
                while (i < count && woken[i] != s.event) ++i;
                if (i == count) {
                    woken[count++] = s.event;
                    IOLockWakeup(gate, s.event, false);
                }
            }
        }
        IOLockUnlock(gate);
        while (retire(owner, 0, true) == kIOReturnSuccess) {}
        dropViews(owner, nullptr);
    }

    IOReturn claim(Event *e)
    {
        IOLockLock(gate);
        unsigned used = 0;
        Event **available = nullptr;
        for (auto &slot : tokens) {
            if (!slot) available = &slot;
            else if (slot->creator == owner) ++used;
        }
        IOReturn result = kIOReturnNoResources;
        if (closed) result = kIOReturnNotOpen;
        else if (available && used < eventPerClient && sequence != UINT64_MAX) {
            e->id = ++sequence;
            e->creator = owner;
            *available = e;
            result = kIOReturnSuccess;
        }
        IOLockUnlock(gate);
        return result;
    }

    IOReturn map(Event *e, uint64_t &address)
    {
        IOMemoryMap *candidate = nullptr;
        IOReturn status;
        for (;;) {
            IOLockLock(gate);
            unsigned used = 0;
            View *available = nullptr, *cached = nullptr;
            for (auto &v : views) {
                if (!v.map) available = &v;
                else if (v.owner == owner) {
                    ++used;
                    if (v.event == e) cached = &v;
                }
            }
            status = kIOReturnSuccess;
            if (closed) status = kIOReturnNotOpen;
            else if (cached) address = cached->map->getAddress();
            else if (!available || used >= viewPerClient) status = kIOReturnNoResources;
            else if (candidate) {
                *available = {owner, e, candidate};
                address = candidate->getAddress();
                candidate = nullptr;
            } else {
                IOLockUnlock(gate);
                candidate = e->page->createMappingInTask(task, 0, kIOMapAnywhere | kIOMapReadOnly);
                if (!candidate || !candidate->getAddress() ||
                    (candidate->getAddress() & (page_size - 1)) || candidate->getLength() != page_size) {
                    OSSafeReleaseNULL(candidate);
                    return kIOReturnNoMemory;
                }
                continue;
            }
            IOLockUnlock(gate);
            break;
        }
        OSSafeReleaseNULL(candidate);
        return status;
    }

    IOReturn create(IOExternalMethodArguments *a)
    {
        if (a->scalarInput[0]) return kIOReturnUnsupported; // no rollback option
        Event *e = OSTypeAlloc(Nx769jSurfaceEvent);
        if (!e || !e->init()) {
            OSSafeReleaseNULL(e);
            return kIOReturnNoMemory;
        }
        IOReturn status = claim(e);
        if (!status) {
            e->page = IOBufferMemoryDescriptor::inTaskWithOptions(
                kernel_task, uint32_t(kIODirectionInOut) | uint32_t(kIOMemoryKernelUserShared),
                page_size, page_size);
            e->word = e->page ? static_cast<uint64_t *>(e->page->getBytesNoCopy()) : nullptr;
            if (!e->word || e->page->getLength() != page_size ||
                (uintptr_t(e->word) & (sizeof(uint64_t)-1))) status = kIOReturnNoMemory;
        }
        uint64_t address = 0;
        mach_port_name_t port = 0;
        if (!status) {
            bzero(e->word, page_size);
            status = map(e, address);
        }
        if (!status) {
            status = IOUserClient::copyPortNameForObjectInTask(task, e, &port);
            if (!status && !nameValid(port)) status = kIOReturnNoResources;
        }
        if (!status) {
            IOLockLock(gate);
            if (closed) status = kIOReturnNotOpen;
            else {
                a->scalarOutput[0] = port;
                a->scalarOutput[1] = address;
                a->scalarOutputCount = 2;
            }
            IOLockUnlock(gate);
        }
        if (status && nameValid(port))
            IOUserClient::adjustPortNameReferencesInTask(task, port, -1);
        e->release();
        return status;
    }

    IOReturn importRight(IOExternalMethodArguments *a)
    {
        Event *e = copyEvent(task, a->scalarInput[0]);
        if (!e) return kIOReturnBadArgument;
        uint64_t address = 0;
        IOReturn status = map(e, address);
        if (!status) {
            IOLockLock(gate);
            if (closed) status = kIOReturnNotOpen;
            else {
                a->scalarOutput[0] = 0;
                a->scalarOutput[1] = address;
                a->scalarOutput[2] = e->id;
                a->scalarOutput[3] = 0; // supportsRollback == false
                a->scalarOutputCount = 4;
            }
            IOLockUnlock(gate);
        }
        e->release();
        return status;
    }

    IOReturn add(IOExternalMethodArguments *a)
    {
        if (!IPC_PORT_VALID(a->asyncWakePort) || !a->asyncReference || a->asyncReferenceCount != 3 ||
            !a->asyncReference[0] || !a->asyncReference[1] || !a->asyncReference[2])
            return kIOReturnBadArgument;
        if (!ensureWorker()) return kIOReturnNoMemory;
        const uint64_t key = a->asyncReference[2];
        IOLockLock(gate);
        unsigned used = 0;
        Listener *available = nullptr;
        for (auto &l : listeners) {
            if (l.owner == owner) ++used;
            else if (!l.owner) available = &l;
        }
        IOReturn status = kIOReturnNoResources;
        if (closed) status = kIOReturnNotOpen;
        else if (lookup(owner, key)) status = kIOReturnExclusiveAccess;
        else if (available && used < listenerPerClient) {
            available->owner = owner;
            available->key = key;
            memcpy(available->ref, a->asyncReference, 3*sizeof(io_user_reference_t));
            status = kIOReturnSuccess;
        }
        IOLockUnlock(gate);
        // Accepted references are balanced on removal or close. A rejected
        // async request is destroyed by the MIG error path.
        return status;
    }

    IOReturn notify(IOExternalMethodArguments *a, Send send)
    {
        const auto *in = a->scalarInput;
        if (!in[1] || !in[2] || !in[3]) return kIOReturnBadArgument;
        Event *e = copyEvent(task, in[0]);
        if (!e) return kIOReturnBadArgument;
        Watch job = {nullptr, nullptr, {in[3], in[2], in[4]}, send, 0, 0};
        bool immediate = false;
        IOLockLock(gate);
        Listener *l = lookup(owner, in[1]);
        IOReturn status = kIOReturnNoResources;
        if (closed) status = kIOReturnNotOpen;
        else if (!l) status = kIOReturnNotFound;
        else if (pending + sending < watchLimit) {
            job.listener = l;
            unsigned used = 0;
            Watch *available = nullptr;
            for (auto &slot : listeners) if (slot.owner == owner) used += slot.pins;
            for (auto &w : watches) {
                if (!w.event) available = &w;
                else if (w.listener->owner == owner) ++used;
            }
            if (used < watchPerClient) {
                if (__atomic_load_n(e->word, __ATOMIC_ACQUIRE) >= job.args[2]) {
                    if (sending < sendLimit) {
                        ++l->pins;
                        ++sending;
                        immediate = true;
                        status = kIOReturnSuccess;
                    }
                } else if (available) {
                    e->retain();
                    job.event = e;
                    *available = job;
                    ++pending;
                    status = kIOReturnSuccess;
                }
            }
        }
        IOLockUnlock(gate);
        if (immediate) status = deliver(job);
        e->release();
        return status;
    }

    IOReturn call(uint32_t op, IOExternalMethodArguments *a, Send send)
    {
        if (!authorized()) return kIOReturnNotPermitted;
        if (op < 36 || op > 41 || op == 37) return kIOReturnUnsupported;
        // This ABI returns scalars only. Reject the variable-output MIG
        // wrapper before an otherwise successful side effect becomes an
        // underrun in IOUserClient.
        if (!a || !send || a->structureInputDescriptor || a->structureOutputDescriptor ||
            a->structureVariableOutputData || a->structureOutputDescriptorSize ||
            a->structureInputSize || a->structureOutputSize) return kIOReturnBadArgument;
        const unsigned ni = op == 40 ? 0 : (op == 39 ? 5 : 1);
        const unsigned no = op == 36 ? 2 : (op == 38 ? 4 : 0);
        if (a->scalarInputCount != ni || a->scalarOutputCount != no ||
            (ni && !a->scalarInput) || (no && !a->scalarOutput) ||
            (op != 40 && (a->asyncWakePort || a->asyncReferenceCount))) return kIOReturnBadArgument;
        switch (op) {
        case 36: return create(a);
        case 38: return importRight(a);
        case 39: return notify(a, send);
        case 40: return add(a);
        case 41:
            if (!a->scalarInput[0]) return kIOReturnBadArgument;
            return retire(owner, a->scalarInput[0], false);
        default: return kIOReturnUnsupported;
        }
    }

    IOReturn signal(uint64_t port, uint64_t value, Send send)
    {
        if (!authorized() || !send) return kIOReturnNotPermitted;
        Event *e = copyEvent(task, port);
        if (!e) return kIOReturnBadArgument;
        IOLockLock(gate);
        IOReturn status = kIOReturnSuccess;
        if (closed) status = kIOReturnNotOpen;
        else if (value < __atomic_load_n(e->word, __ATOMIC_ACQUIRE))
            status = kIOReturnBadArgument;
        else {
            __atomic_store_n(e->word, value, __ATOMIC_RELEASE);
            if (sleeping) IOLockWakeup(gate, e, false);
            // A registration arriving after publication delivers immediately.
            // A racing signal may claim a watch first. Each slot is claimed once.
            for (auto &w : watches) {
                if (w.event != e || w.args[2] > value || w.due || w.listener->closing) continue;
                Watch claimed = {};
                if (!claimWatch(w, claimed)) {
                    // The value is already visible. Keep the accepted
                    // request charged until a sender frees capacity.
                    w.due = mach_absolute_time() | 1ull;
                    continue;
                }
                IOLockUnlock(gate);
                const auto rc = deliver(claimed);
                if (!status && rc) status = rc;
                IOLockLock(gate);
            }
            schedule();
        }
        IOLockUnlock(gate);
        e->release();
        return status;
    }

    IOReturn wait(uint64_t port, uint64_t target, uint64_t timeoutMS)
    {
        if (!authorized()) return kIOReturnNotPermitted;
        // NativeMetal V2 forwards negative timeoutSeconds as UINT64_MAX.
        // Preserve the full sentinel before narrowing finite millisecond waits.
        const bool forever = timeoutMS == UINT64_MAX;
        if (!forever && timeoutMS > UINT32_MAX) return kIOReturnUnsupported;
        uint64_t deadline = 0;
        if (!forever) clock_interval_to_deadline(uint32_t(timeoutMS), kMillisecondScale, &deadline);
        Event *e = copyEvent(task, port);
        if (!e) return kIOReturnBadArgument;
        IOReturn status = kIOReturnSuccess;
        IOLockLock(gate);
        while (true) {
            if (closed) { status = kIOReturnAborted; break; }
            if (__atomic_load_n(e->word, __ATOMIC_ACQUIRE) >= target) break;
            if (!forever && (!timeoutMS || mach_absolute_time() >= deadline)) {
                status = kIOReturnTimeout;
                break;
            }
            if (sleeping >= waitLimit || waiters >= waitPerClient) {
                status = kIOReturnNoResources;
                break;
            }
            Sleeper *slot = nullptr;
            for (auto &s : sleepers) if (!s.event) { slot = &s; break; }
            if (!slot) { status = kIOReturnNoResources; break; }
            *slot = {owner, e};
            ++waiters;
            ++sleeping;
            const auto reason = forever ? IOLockSleep(gate, e, THREAD_ABORTSAFE) :
                IOLockSleepDeadline(gate, e, deadline, THREAD_ABORTSAFE);
            *slot = {};
            --sleeping;
            --waiters;
            if (reason != THREAD_AWAKENED &&
                __atomic_load_n(e->word, __ATOMIC_ACQUIRE) < target) {
                status = !forever && !closed && reason == THREAD_TIMED_OUT ?
                    kIOReturnTimeout : kIOReturnAborted;
                break;
            }
        }
        IOLockUnlock(gate);
        e->release();
        return status;
    }
};
} // namespace nx_events

void Nx769jSurfaceEvent::free()
{
    if (id) nx_events::unpublish(this);
    OSSafeReleaseNULL(page);
    OSObject::free();
}
