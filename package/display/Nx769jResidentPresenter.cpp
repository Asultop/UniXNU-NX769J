// SPDX-License-Identifier: BSD-2-Clause-Patent
// Keep the A750 and GOP handoff ABI in the same kernel as the driver graph.
#include "Nx769jGpuPresenter.inc"
#include "Nx769jDirectLatch.h"
#include "Nx769jHalfCopy.h"
#include "Nx769jPixelProof.h"
#include "Nx769jResidentFence.h"
#include "Nx769jCopyTrace.h"
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <IOKit/IOInterruptEventSource.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOPlatformExpert.h>
#include <libkern/c++/OSArray.h>
#include <mach/mach_time.h>
#include <NativeHalfCodes.h>
#include <kern/clock.h>
#ifndef NX769J_RESIDENT_DIRECT
#define NX769J_RESIDENT_DIRECT 0
#endif
#ifndef NX769J_DISPLAY_TICKET_AUDIT
#define NX769J_DISPLAY_TICKET_AUDIT 0
#endif
#if NX769J_DISPLAY_TICKET_AUDIT
#include "../gpu/Nx769jDisplayFence.h"
extern "C" bool nx769j_surface_ticket(IOMemoryDescriptor *, uint64_t *, uint32_t, uint32_t *);
#endif
extern "C" {
#include "Nx769jFenceWake.inc"
}
extern "C" unsigned native_legacy_refresh_hz(void);
#if defined(NX769J_TB_BRIDGE) && NX769J_TB_BRIDGE
extern "C" void nx769j_tb_latch(uint64_t);
#endif
extern "C" bool native_adreno_fences_detail(uint32_t *, uint32_t *, uint32_t *);
extern "C" bool nx769j_display_idle(uint32_t *);
extern "C" void flush_dcache64(addr64_t, unsigned, int);
extern "C" void nx769j_preview_start(void);
extern "C" bool nx769j_preview_mini(const uint32_t *, uint32_t, uint64_t);
extern "C" bool nx769j_preview_copy(const volatile uint32_t *, uint32_t, uint32_t, uint32_t, uint32_t);
extern "C" void nx769j_gc_status(void);
static void nxCompleteOffer(void *display, int status, bool closed);
namespace {
struct ResidentSwap {
    IOLock *gate;
    IOMemoryDescriptor *input;
    bool pending;
    bool retiredClose;
    int result;
    bool leaseProbe;
    bool restoring;
    uint64_t replied;
};
static ResidentSwap swap;
// Publish a completed staging store or a confirmed direct page. Revoke
// under the offer gate before any subsequent conversion can write it.
static uint64_t deferredStore;
static uint32_t deferredCopy;
static const uint32_t *deferredPage;
static IOService *residentPresenter;
#ifdef NX769J_GOP_MAINLINE
// The presenter calls these hooks under its own gate. The copy worker
// publishes one outstanding offer before dropping swap.gate. Never take
// a second gate or poll a fence from the presenter callbacks.
enum OfferPhase : unsigned { Idle, Prepared, Bound, Delivered };
static unsigned offerPhase;
#endif
#ifdef NX769J_GOP_CLIENT_CLOSE
#if defined(NX769J_GPU_WRITER) && NX769J_GPU_WRITER
// Reporting only. Keep the NXW1 shape with all grant fields zero.
static bool nxWriterEnabled;
static uint32_t nxWriterCounts[8];
static constexpr uint32_t nxWriterMagic = 0x4e585731u;
struct NxWriterRequest { uint64_t sequence; uint32_t magic, value[8], reserved; };
struct NxWriterReply { SlotMapping lease; uint32_t magic, surface; uint64_t epoch; };
struct NxWriterPair { uint64_t address; uint32_t magic, reserved; };
static_assert(sizeof(NxWriterRequest) == 48 && sizeof(NxWriterReply) == 40 && sizeof(NxWriterPair) == 16);
#endif
// Both AGX open types enter here. Only the worker that called WAIT_SWAP
// can close the channel. Its Metal command connections have other identities.
extern "C" IOReturn nx769j_gop_client_call(const void *, uint32_t, task_t, const void *,
                                            size_t, void *, size_t);
extern "C" void nx769j_gop_client_closed(const void *);

extern "C" IOReturn nx769j_gop_client_call(const void *client, uint32_t op, task_t task,
                                            const void *in, size_t inSize, void *out, size_t outSize) {
    if (!task || task != current_task() || task != __atomic_load_n(&compositor, __ATOMIC_ACQUIRE))
        return kIOReturnNotReady;
    const bool wait = op == NGP_METHOD_WAIT_SWAP && in && inSize == sizeof(NGPWait) &&
                      out && outSize == sizeof(NGPSwap);
    if (!nxGopOwner.admit(client, wait)) return kIOReturnNotReady;
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
    if (nxWriterEnabled && op==NGP_METHOD_PRESENT && in && out &&
        ((inSize==sizeof(nx_tb::Request) && outSize==sizeof(nx_tb::MappingReply)) ||
         (inSize==sizeof(nx_tb::Receipt) && outSize==sizeof(uint64_t))))
        return nx_tb::call(task,in,inSize,out);
#endif
#if defined(NX769J_GPU_WRITER) && NX769J_GPU_WRITER
    if (nxWriterEnabled && op == NGP_METHOD_PRESENT && in && out) {
        if (inSize == sizeof(uint32_t) && outSize == sizeof(NxWriterPair)) {
            uint32_t magic = 0;
            memcpy(&magic, in, sizeof(magic));
            if (magic != nxWriterMagic) return kIOReturnBadArgument;
            const NxWriterPair pair{0, magic, 0};
            memcpy(out, &pair, sizeof(pair));
            return kIOReturnSuccess;
        }
        if (inSize == sizeof(NxWriterRequest) && outSize == sizeof(NxWriterReply)) {
            NxWriterRequest request{};
            memcpy(&request, in, sizeof(request));
            if (request.magic != nxWriterMagic || request.reserved || !request.sequence) return kIOReturnBadArgument;
            NxWriterReply reply{};
            const auto result = native_gop_handoff_call(op, task, &request.sequence, sizeof(request.sequence),
                                                        &reply.lease, sizeof(reply.lease));
            if (result != kIOReturnSuccess) return result;
            reply.magic = nxWriterMagic;
            for (unsigned i = 0; i < 8; ++i)
                __atomic_store_n(&nxWriterCounts[i], request.value[i], __ATOMIC_RELAXED);
            memcpy(out, &reply, sizeof(reply));
            return kIOReturnSuccess;
        }
    }
#endif
    return native_gop_handoff_call(op, task, in, inSize, out, outSize);
}

extern "C" void nx769j_gop_client_closed(const void *client) {
    if (!nxGopOwner.close(client)) return;
    auto *presenter = OSDynamicCast(NativeGOPPresenter, residentPresenter);
    if (presenter) presenter->closeHandoff();
}

// Run on the copy worker outside swap.gate. Never treat timeout, failure
// notification, CP time, or a cached idle value alone as retirement.
static void nxRetireClosedOffer() {
    auto *presenter = OSDynamicCast(NativeGOPPresenter, residentPresenter);
    if (!presenter) return;
    uint32_t idle = 0, submitted = 0, retired = 0, detail[3] = {};
    const bool quiet = nx769j_display_idle(&idle) && idle &&
        native_adreno_fences_detail(&submitted, &retired, detail) &&
        detail[2] == 2 && submitted == idle && retired == idle;
    const auto safe = [&](uint64_t sequence, bool delivered) {
        if (__atomic_load_n(&slotBusy, __ATOMIC_ACQUIRE) ||
            __atomic_load_n(&completedSlot, __ATOMIC_ACQUIRE)) return false;
        const unsigned asked = __atomic_load_n(&askedSlot, __ATOMIC_ACQUIRE);
        const uint64_t issued = __atomic_load_n(&issuedSequence, __ATOMIC_ACQUIRE);
        // A never-delivered offer could not have granted a writer.
        if (!delivered) return !issued && !asked;
        if (!quiet || issued != sequence || asked > 3 ||
            asked != __atomic_load_n(&reservedSlot, __ATOMIC_ACQUIRE) ||
            __atomic_load_n(&nxRetiredSequence, __ATOMIC_ACQUIRE) != sequence) return false;
        const uint32_t ticket = __atomic_load_n(&nxRetiredTicket, __ATOMIC_RELAXED);
        const int32_t pid = nx769j_presenter_pid();
        uint32_t last = 0;
        if (!ticket || pid <= 0 || int32_t(retired - ticket) < 0 ||
            !gcCp.get(sequence, uint32_t(pid), ticket) ||
            !nx769j_display_idle(&last) || last != idle) return false;
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
        // After terminal close no new write can start. A missing user
        // receipt can only cancel, never publish, a retired companion.
        const uint64_t writing=__atomic_load_n(&nx_tb::writing,__ATOMIC_ACQUIRE);
        if (writing) {
            if (writing!=sequence || !asked || !nxGopOwner.closed()) return false;
            const auto &s=nx_tb::slots[asked-1];
            if (s.sequence!=sequence || s.linearTicket!=ticket || s.conflict ||
                (s.firstWriteFence && (int32_t(last-s.firstWriteFence)<0 ||
                !nx_tb::retired.get(sequence,uint32_t(pid),s.firstWriteFence)))) return false;
            __atomic_store_n(&nx_tb::accepted,0ull,__ATOMIC_RELEASE);
            __atomic_store_n(&nx_tb::writing,0ull,__ATOMIC_RELEASE);
        }
#endif
        uint64_t pending = sequence;
        if (!__atomic_compare_exchange_n(&issuedSequence, &pending, 0ull, false,
                                         __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return false;
        frameCosts.close(sequence);
        return true;
    };
    if (presenter->retireHandoff(&swap, safe, [](void *display) {
            nxCompleteOffer(display, kIOReturnAborted, true);
        }))
        IOLog("NX769J GOP closed offer retired\n");
}
#endif
static uint64_t presentFirstTicks, presentLastTicks;
static uint32_t presentOffers, presentCompletions, previewCopies;
static nx769j_resident::Producer producer;
static uint32_t producerWaits, producerRetries, cpuFrames;
static uint64_t copyTicks;

// The single copy worker owns the listener for the lifetime of the kernel.
// The GPU calls it under the watch lock after dropping the submission lock.
// A lost hint costs at most one timer interval. Never wait on either lock
// here, and never take the watch lock while holding the producer gate.
static IOLock *producerGate;
static bool producerSignalled;
// Only the copy loop changes this pair. Publish it before arming the
// watch and disarm or consume under nxWakeLock before clearing it. The
// callback runs under that lock and never takes the framebuffer lock.
struct ProducerWake {
    IOInterruptEventSource *event;
    uint64_t queued;
    bool unlock = false;
};
static ProducerWake producerWake;
#if NX769J_DISPLAY_TICKET_AUDIT
// Startup precedes AppleCLCD. Only the serialized copy worker uses this
// scratch after startup. No descriptor or frame reference escapes the call.
struct TicketAudit {
    using Surface = nx769j_fence::Surface;
    static constexpr size_t bytes = sizeof(uint64_t) * Surface::Slots;
    static constexpr uint64_t sourceBytes = 8960ull * 2480;
    static_assert(bytes == 65536 && sourceBytes / 4096 <= Surface::Limit && Surface::Probes == 64);
    uint64_t *scratch;
    uint64_t lastQueued;
    uint32_t single, samples;

    void start() {
        scratch = static_cast<uint64_t *>(IOMallocZeroData(bytes));
        printf("NX769J TICKET armed=%u\n", unsigned(scratch != nullptr));
    }

    // The wait has already returned false and disarmed the listener.
    // A zero writer only describes active jobs at query time. The sole
    // job can finish during the walk, so this is never a readiness test.
    void deferred(IOMemoryDescriptor *memory, uintptr_t source, uint64_t stride,
                  const nx769j_resident::CopyTrace *trace, uint64_t queued) {
        if (!scratch || !producerGate || !single || !producer.captured || producer.target != single ||
            !trace || trace->attempts != 1 || queued <= lastQueued || stride != 8960) return;
        auto *buffer = OSDynamicCast(IOBufferMemoryDescriptor, memory);
        if (!buffer || buffer->getLength() != sourceBytes ||
            uintptr_t(buffer->getBytesNoCopy()) != source) return;
        lastQueued = queued;
        uint32_t writer = 0;
        const uint64_t startTime = mach_absolute_time();
        // One try-lock inside the GPU helper. At most 5425 source pages
        // outside that lock and 16384 writable pages under it.
        const bool exact = nx769j_surface_ticket(memory, scratch, single, &writer);
        uint64_t ns = 0, queuedNs = 0;
        absolutetime_to_nanoseconds(mach_absolute_time() - startTime, &ns);
        absolutetime_to_nanoseconds(queued, &queuedNs);
        const bool stop = ++samples >= 16 || ns >= 1000000;
        if (stop) {
            IOFreeData(scratch, bytes);
            scratch = nullptr;
        }
        printf("NX769J TICKET q=%llu target=%u exact=%u writer=%u ns=%llu stop=%u\n",
               (unsigned long long)(queuedNs / 1000), single, unsigned(exact), exact ? writer : 0u,
               (unsigned long long)ns, unsigned(stop));
    }
};
static TicketAudit ticketAudit{};
#endif
static void signalProducer(void *context)
{
    if (producerWake.event) {
        producerWake.event->interruptOccurred(nullptr, nullptr, 0);
        return;
    }
    auto *gate = static_cast<IOLock *>(context);
    if (!IOLockTryLock(gate)) return;
    producerSignalled = true;
    IOLockWakeup(gate, &producer, false);
    IOLockUnlock(gate);
}

// Retry short waits on the copy worker without blocking the vsync timer.
// On a longer wait AppleCLCD retains the same frame for the next callback.
static bool producerReady(ProducerWake retry = {})
{
    // A normal tick can win the race with the one-shot notification.
    // Invalidate the old watch before querying or arming a blocking wait.
    if (producerWake.event) {
        nxDisarmDisplayWatch();
        producerWake = {};
    }
    uint32_t previous = 0;
    bool known = false, advanced = false, busy = false;
    auto query = [&](uint32_t *submitted, uint32_t *retired, uint32_t *detail) {
        const bool valid = native_adreno_fences_detail(submitted, retired, detail);
        busy = !valid && detail[2] == 1;
#if NX769J_DISPLAY_TICKET_AUDIT
        ticketAudit.single = valid && *submitted - *retired == 1u ? *submitted : 0u;
#endif
        if (valid) {
            if (known && int32_t(*retired - previous) > 0) advanced = true;
            previous = *retired;
        }
        known = valid;
        return valid;
    };
    auto ready = [&] { return producer.ready(query, nx769j_display_idle); };
    if (ready()) return true;
    ++producerWaits;
    if (!producerGate) {
        producerGate = IOLockAlloc();
        if (!producerGate) return false;
        nxRegisterDisplayWake(signalProducer, producerGate);
    }
    bool interrupted = false;
    for (unsigned i = 0; i < 6; ++i) {
        // Extend only a moving, still incomplete global prefix. Each
        // extension must earn the next one with another observed advance.
        if (i >= 4) {
            if (!known || !producer.captured || !advanced) break;
            advanced = false;
        }
        uint64_t deadline;
        clock_interval_to_deadline(i < 4 ? 150 : 400, kMicrosecondScale, &deadline);
        IOLockLock(producerGate);
        producerSignalled = false;
        IOLockUnlock(producerGate);
        nxArmDisplayWatch(known && producer.captured ? producer.target : 0);
        // Close the race between the first query and arming the watch.
        // One early hint may cause a recheck, but cannot consume the
        // remainder of the interval or restart its absolute deadline.
        bool done = ready();
        for (unsigned attempt = 0; !done && attempt < 2 && mach_absolute_time() < deadline; ++attempt) {
            IOLockLock(producerGate);
            const auto result = producerSignalled ? THREAD_AWAKENED :
                IOLockSleepDeadline(producerGate, &producer, deadline, THREAD_ABORTSAFE);
            producerSignalled = false;
            IOLockUnlock(producerGate);
            if (result != THREAD_TIMED_OUT && result != THREAD_AWAKENED) {
                interrupted = true;
                break;
            }
            done = ready();
            if (result == THREAD_TIMED_OUT) break;
        }
        nxDisarmDisplayWatch();
        if (done) return true;
        if (interrupted) break;
    }
    // A busy last query can leave the first attempt without a target.
    // Subscribe once to the next driver unlock, then recheck under the
    // same head. A newly discovered pending prefix gets a fence watch.
    // Unpublished, poisoned and interrupted queries keep the timer path.
    if (!interrupted && busy && retry.event && retry.queued) {
        producerWake = {retry.event, retry.queued, true};
        nxArmDisplayWatch(0);
        const bool done = ready();
        if (done || !busy) {
            nxDisarmDisplayWatch();
            producerWake = {};
            if (done) return true;
        }
    }
    if (!interrupted && known && retry.event && retry.queued && producer.captured && producer.target) {
        producerWake = retry;
        nxArmDisplayWatch(producer.target);
        if (ready()) {
            nxDisarmDisplayWatch();
            producerWake = {};
            return true;
        }
    }
    ++producerRetries;
    if (producerRetries <= 3 || !(producerRetries % 120))
        printf("NX769J PRODUCER waits=%u deferred=%u captured=%u target=%u\n",
               producerWaits, producerRetries, unsigned(producer.captured), producer.target);
    return false;
}

// Exercise the same scanout lease and Method 19 submission as DIRECT.
// The DPU retains its current source while this one offscreen job runs.
static bool offerLeaseProbe()
{
    static bool attempted;
    unsigned enabled = 0;
    if (attempted || __atomic_load_n(&presentCompletions, __ATOMIC_RELAXED) < 120 ||
        !PE_parse_boot_argn("nx769j-lease-probe", &enabled, sizeof(enabled)) ||
        enabled != 1 || nx769j_dpu_pipe_mask() != 3) {
        return false;
    }
    attempted = true;
    // R89 pairs VIG0 and VIG1 at the same splash address. Refuse a lease
    // unless the current pair still points at the firmware framebuffer.
    auto *mdss = IODeviceMemory::withRange(0x0ae00000, 0x17000);
    auto *view = mdss ? mdss->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    if (mdss) mdss->release();
    if (!view) return false;
    auto *registers = reinterpret_cast<volatile const uint32_t *>(view->getVirtualAddress());
    const bool safe = registers && view->getLength() >= 0x17000 &&
        (registers[0x16018 / 4] & 3u) == 0 &&
        registers[0x5014 / 4] == 0xe3940000u &&
        registers[0x7014 / 4] == 0xe3940000u &&
        registers[0x5024 / 4] == 4464 && registers[0x7024 / 4] == 4464 &&
        (registers[0x16018 / 4] & 3u) == 0;
    view->release();
    if (!safe) {
        printf("NX769J lease probe splash=refused\n");
        return false;
    }
    if (!nx769j_gc_reserve(0)) {
        printf("NX769J lease probe reserve=refused\n");
        return false;
    }
    printf("NX769J lease probe reserve=0 completed=%u\n",
           __atomic_load_n(&presentCompletions, __ATOMIC_RELAXED));
    return true;
}

static IOMemoryMap *mapDevice(uint64_t base, uint64_t bytes)
{
    IODeviceMemory *memory = IODeviceMemory::withRange(base, bytes);
    IOMemoryMap *view = memory ? memory->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    if (memory) memory->release();
    return view;
}

// The copy worker owns the probe and any late restoration under swap.gate.
// Keep the register mapping until a post-flush frame confirms the splash.
static IOMemoryMap *restoreMapping;
static nx769j_direct_latch::Observation restoreProof;

static bool confirmSplashRecovery()
{
    if (!restoreMapping) return false;
    auto *registers = reinterpret_cast<volatile uint32_t *>(restoreMapping->getVirtualAddress());
    if (!registers) return false;
    auto read = [&](uint32_t offset) { return registers[offset / 4]; };
    if (!restoreProof.posted) {
        auto write = [&](uint32_t offset, uint32_t value) {
            registers[offset / 4] = value;
            __asm__ volatile("dsb sy" ::: "memory");
        };
        nx769j_direct_latch::postWhenIdle(read, write, nx769j_direct_latch::kSplash, restoreProof);
        return false;
    }
    uint32_t frame = 0;
    if (!restoreProof.confirm(read, nx769j_direct_latch::kSplash, &frame)) return false;
    OSSafeReleaseNULL(restoreMapping);
    printf("NX769J DIRECT late restore frame=%u\n", frame);
    return true;
}

// True means the probe never posted a slot, or the hardware has returned
// to the firmware framebuffer. Only then may the worker release the lease.
static bool probeDirectLatch(unsigned slot)
{
    if (slot != 0) {
        printf("NX769J DIRECT latch slot=%u refused\n", slot);
        return true;
    }
    IOMemoryMap *mdss = mapDevice(0x0ae00000, nx769j_direct_latch::kMdssBytes);
    IOMemoryMap *page = mapDevice(nx769j_direct_latch::kSlot0, frameBytes);
    auto *registers = mdss ? reinterpret_cast<volatile uint32_t *>(mdss->getVirtualAddress()) : nullptr;
    auto *pixels = page ? reinterpret_cast<const volatile uint32_t *>(page->getVirtualAddress()) : nullptr;
    if (!registers || mdss->getLength() < nx769j_direct_latch::kMdssBytes ||
        !pixels || page->getLength() < frameBytes) {
        printf("NX769J DIRECT latch map=failed\n");
        OSSafeReleaseNULL(page);
        OSSafeReleaseNULL(mdss);
        return true;
    }
    __asm__ volatile("dsb sy" ::: "memory");
    const uint32_t hash = nx769j_pixel::digest(pixels);
    auto read = [&](uint32_t offset) { return registers[offset / 4]; };
    auto write = [&](uint32_t offset, uint32_t value) {
        registers[offset / 4] = value;
        __asm__ volatile("dsb sy" ::: "memory");
    };
    const unsigned mask = nx769j_dpu_pipe_mask();
    if (mask != nx769j_direct_latch::kPipeMask) {
        printf("NX769J DIRECT latch slot=0 skipped posted=0 mask=%x\n", mask);
        page->release();
        mdss->release();
        return true;
    }
    uint32_t shown = 0, restored = 0;
    nx769j_direct_latch::Observation probe;
    // postWhenIdle checks both pipes in one frame immediately before writing.
    // Let its bounded loop retry a crossed sample while the slot is offscreen.
    unsigned preflightWaits = 0;
    auto wait = [&](unsigned us) {
        if (!probe.posted) ++preflightWaits;
        IODelay(us);
    };
    const bool latched = nx769j_direct_latch::flipAndConfirm(
        read, write, wait, nx769j_direct_latch::kSlot0, &shown, &probe);
    if (!probe.posted) {
        printf("NX769J DIRECT latch slot=0 skipped posted=0 pre_waits=%u\n", preflightWaits);
        page->release();
        mdss->release();
        return true;
    }
    const bool recovered = nx769j_direct_latch::flipAndConfirm(
        read, write, wait, nx769j_direct_latch::kSplash, &restored, &restoreProof);
    if (!recovered) {
        printf("NX769J DIRECT restore pending posted=%u\n", unsigned(restoreProof.posted));
    }
    printf("NX769J DIRECT latch slot=0 confirmed=%u restore=%u frame=%u..%u hash=%x left=%x right=%x pre_waits=%u\n",
           unsigned(latched), unsigned(recovered), shown, restored, hash,
           registers[(nx769j_direct_latch::kVig0 + 0x14) / 4],
           registers[(nx769j_direct_latch::kVig1 + 0x14) / 4], preflightWaits);
    page->release();
    if (recovered) mdss->release();
    else restoreMapping = mdss;
    return recovered;
}

static void samplePreview(uintptr_t pixels)
{
    if (!pixels) return;
    nx769j_preview_copy(reinterpret_cast<const volatile uint32_t *>(pixels),
                        1116, 2480, __atomic_add_fetch(&previewCopies, 1u, __ATOMIC_RELAXED), 1116);
}

#if NX769J_RESIDENT_DIRECT
#include "Nx769jResidentScanout.inc"
#endif

static void reportPresentation(void)
{
    if (!presentFirstTicks) { presentFirstTicks=presentLastTicks; return; }
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(presentLastTicks - presentFirstTicks, &ns);
    if (!ns) return;
    const uint64_t fpsMilli = (uint64_t(60) * 1000000000000ULL) / ns;
    const uint32_t done = __atomic_load_n(&presentCompletions, __ATOMIC_RELAXED);
    if ((done % 60) == 1) {
        uint64_t copyNs = 0;
        absolutetime_to_nanoseconds(copyTicks, &copyNs);
        printf("NX769J PRESENT offers=%u completions=%u fps_milli=%llu panel_hz=%u waits=%u deferred=%u cpu=%u copy_us=%llu\n",
               __atomic_load_n(&presentOffers, __ATOMIC_RELAXED),done,(unsigned long long)fpsMilli,
               native_legacy_refresh_hz(),producerWaits,producerRetries,cpuFrames,
               (unsigned long long)(copyNs / 1000));
        presentFirstTicks=presentLastTicks;
    }
}
}
extern "C" bool nx769j_resident_presenter_start(void) {
    if (residentPresenter) return true;
    PE_Video video={};
    if (PE_current_console(&video) || video.v_baseAddr!=0xe3940000ULL ||
        video.v_width!=1116 || video.v_height!=2480 || video.v_rowBytes!=4464 ||
        video.v_depth!=32 || video.v_rotate) return false;
    IORegistryEntry *entry=IORegistryEntry::fromPath("/arm-io/disp0",gIODTPlane);
    IOService *nub=OSDynamicCast(IOService,entry);
    IOService *home=IOService::getResourceService();
    if (!nub || !home) { OSSafeReleaseNULL(entry);return false; }
    if (!nub->getProperty(gIODeviceMemoryKey)) {
        IODeviceMemory *memory=IODeviceMemory::withRange(video.v_baseAddr,frameBytes);
        const OSObject *objects[]={memory};
        OSArray *ranges=memory ? OSArray::withObjects(objects,1) : nullptr;
        OSSafeReleaseNULL(memory);
        if (!ranges) { entry->release();return false; }
        nub->setDeviceMemory(ranges);
        ranges->release();
    }
    IOService *presenter=native_gop_presenter_create();
    if (presenter) native_gop_presenter_set_source(presenter,nub);
    bool attached=presenter && presenter->init() && presenter->attach(home);
    bool started=attached && presenter->start(home);
    if (!started) {
        if (attached) presenter->detach(home);
        OSSafeReleaseNULL(presenter);
    } else residentPresenter=presenter;
    entry->release();
    if (started) {
#if NX769J_RESIDENT_DIRECT
        unsigned enabled = 1;
        PE_parse_boot_argn("nx769j-direct", &enabled, sizeof(enabled));
        direct.requested = enabled == 1;
#ifdef NX769J_GOP_CLIENT_CLOSE
#if defined(NX769J_GPU_WRITER) && NX769J_GPU_WRITER
        unsigned writerMode = 0;
        PE_parse_boot_argn("nx-writer", &writerMode, sizeof(writerMode));
        nxWriterEnabled = direct.requested && writerMode == 1;
#endif
        unsigned sampleDelta = 0;
        PE_parse_boot_argn("nx-rgb", &sampleDelta, sizeof(sampleDelta));
        direct.delta.enabled = direct.requested && sampleDelta == 1;
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
        unsigned ubwc=0;
        PE_parse_boot_argn("nx-ub",&ubwc,sizeof(ubwc));
        if (nxWriterEnabled && direct.delta.enabled) nx_tb::init(ubwc);
#endif
#endif
#if NX769J_DISPLAY_TICKET_AUDIT
        if (direct.requested) ticketAudit.start();
#endif
        printf("NX769J DIRECT resident=%u panel_hz=%u mask=%x\n",
               unsigned(direct.requested), native_legacy_refresh_hz(), nx769j_dpu_pipe_mask());
#endif
        nx769j_preview_start();
    }
    return started;
}

extern "C" void nx769j_queue_status(void);
#if DEVELOPMENT || DEBUG
extern "C" void nx769j_waitq_report(void);
#endif
extern "C" void nx769j_preview_status(void) {
    nx769j_gc_status();
    nx769j_queue_status();
#if DEVELOPMENT || DEBUG
    // The preview status thread runs outside the interrupt-masked path.
    nx769j_waitq_report();
#endif
    printf("NX769J PRESENT offers=%u completions=%u copies=%u panel_hz=%u\n",
           __atomic_load_n(&presentOffers, __ATOMIC_RELAXED),
           __atomic_load_n(&presentCompletions, __ATOMIC_RELAXED),
           __atomic_load_n(&previewCopies, __ATOMIC_RELAXED), native_legacy_refresh_hz());
#if NX769J_RESIDENT_DIRECT
    printf("NX769J DIRECT posts=%u confirmed=%u pending=%u\n",
           __atomic_load_n(&direct.posted, __ATOMIC_RELAXED),
           __atomic_load_n(&direct.confirmed, __ATOMIC_RELAXED),
           unsigned(__atomic_load_n(&direct.wake, __ATOMIC_ACQUIRE)));
#if defined(NX769J_GPU_WRITER) && NX769J_GPU_WRITER
    if (nxWriterEnabled) {
        uint32_t v[8];
        for (unsigned i = 0; i < 8; ++i)
            v[i] = __atomic_load_n(&nxWriterCounts[i], __ATOMIC_RELAXED);
        printf("NX769J WRITER total=%u capture=%u other=%u segmented=%u retried=%u reused=%u waited=%u failed=%u\n",
               v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7]);
    }
#endif
#endif
}

extern "C" bool nx769j_resident_flip_pending(void) {
#if NX769J_RESIDENT_DIRECT
    return __atomic_load_n(&direct.wake, __ATOMIC_ACQUIRE);
#else
    return false;
#endif
}

// Only the serialized AppleCLCD copy loop calls these two entry points.
extern "C" nx769j_resident::FlipAction nx769j_resident_flip_poll(void) {
#if NX769J_RESIDENT_DIRECT
    return direct.pollForWork();
#else
    return nx769j_resident::FlipAction::None;
#endif
}

extern "C" bool nx769j_resident_recheck_pending(void) {
#if NX769J_RESIDENT_DIRECT
    return direct.retryArmed && direct.pending >= 0 && !direct.restoring && !direct.disabled;
#else
    return false;
#endif
}

// Called only by the copy loop, outside the display lock. A successful
// wait on one GPU ring is a hint. Confirm the global prefix before asking
// AppleCLCD to retry this head. present() checks the frozen target again.
extern "C" uint64_t nx769j_resident_producer_retry(IOInterruptEventSource *event) {
    if (!event || producerWake.event != event) return 0;
    const auto signal = nx769j_display_consume(producerGate);
    if (!signal) return 0;
    const auto watch = producerWake;
    producerWake = {};
    if (!watch.queued || signal != (watch.unlock ? 1u : 2u)) return 0;
#if NX769J_RESIDENT_DIRECT
    if (!direct.requested || direct.disabled || direct.paused || direct.restoring ||
        !direct.modeReady() || swap.input) return 0;
#endif
    // An unlock only permits a new query. A successful proof here is
    // deliberately local. present() must still check the retained source.
    auto frozen = producer;
    if (!frozen.published || (!watch.unlock && (!frozen.captured || !frozen.target))) return 0;
    bool busy = false;
    auto query = [&](uint32_t *submitted, uint32_t *retired, uint32_t *detail) {
        const bool valid = native_adreno_fences_detail(submitted, retired, detail);
        busy = !valid && detail[2] == 1;
        return valid;
    };
    if (frozen.ready(query, nx769j_display_idle)) return watch.queued;
    // A completion can arrive under the submit lock. Cover only this
    // lost wake, with one arm/recheck and no recursive unlock watch.
    if (!busy || watch.unlock) return 0;
    producerWake = {event, watch.queued, true};
    nxArmDisplayWatch(0);
    const bool done = frozen.ready(query, nx769j_display_idle);
    if (!done && busy) return 0;
    nxDisarmDisplayWatch();
    producerWake = {};
    return done ? watch.queued : 0;
}

extern "C" uintptr_t nx769j_resident_capture(uintptr_t gop) {
#if NX769J_RESIDENT_DIRECT
    if (direct.restoring || direct.pending >= 0 || swap.restoring) return 0;
    if (direct.front >= 0) {
        if (nx769j_dpu_pipe_mask() != latch::kPipeMask ||
#if defined(NX769J_TB_UBWC) && NX769J_TB_UBWC
            !direct.pageReady()) return 0;
#else
            !latch::pageReady(direct.reader(), direct.address(direct.front))) return 0;
#endif
        return direct.pixels(direct.front);
    }
#endif
    return gop;
}

extern "C" uint64_t nx769j_mini_pending(void) {
    return __atomic_load_n(&deferredStore, __ATOMIC_ACQUIRE);
}

// A published store also publishes the permanent gate. Borrow the current
// target for one row only. No pointer escapes the gate and no lock spans
// a CDC operation. A new offer between rows invalidates the whole sample.
extern "C" bool nx769j_mini_read(uint64_t store, uint32_t *copy, unsigned y,
                                  void (*sample)(unsigned, const uint32_t *)) {
    if (!store || nx769j_mini_pending() != store || !IOLockTryLock(swap.gate)) return false;
    bool valid = false;
    if (nx769j_mini_pending() == store && !swap.input && !swap.pending) {
        const auto *pixels = deferredPage;
        if (pixels && !(reinterpret_cast<uintptr_t>(pixels) & 3)) {
            *copy = deferredCopy;
            sample(y, pixels);
            valid = true;
        }
    }
    IOLockUnlock(swap.gate);
    return valid;
}

#ifdef NX769J_GOP_MAINLINE
extern "C" bool native_legacy_gpu_offer_admit(void *display) {
    return display == &swap && residentPresenter &&
        __atomic_load_n(&offerPhase, __ATOMIC_ACQUIRE) == OfferPhase::Prepared &&
        nx769j_gc_target() && nx769j_dpu_pipe_mask() == 3;
}

extern "C" void native_legacy_gpu_bind(void *display, IOService *presenter) {
    if (display != &swap || !presenter || presenter != residentPresenter) return;
    unsigned expected = OfferPhase::Prepared;
    __atomic_compare_exchange_n(&offerPhase, &expected, OfferPhase::Bound, false,
                                __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
}

extern "C" __attribute__((visibility("hidden"))) void native_legacy_gpu_delivered(void *display) {
    if (display != &swap) return;
    unsigned expected = OfferPhase::Bound;
    __atomic_compare_exchange_n(&offerPhase, &expected, OfferPhase::Delivered, false,
                                __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
}
#endif

static void nxCompleteOffer(void *display, int status, bool closed) {
    if (display!=&swap || !swap.gate) return;
    IOLockLock(swap.gate);
    if (swap.pending) {
#ifdef NX769J_GOP_MAINLINE
        const auto phase = __atomic_exchange_n(&offerPhase, OfferPhase::Idle, __ATOMIC_ACQ_REL);
        if (!closed && status == kIOReturnSuccess && phase != OfferPhase::Delivered)
            status = kIOReturnNotReady;
#endif
        // NativeGopScanout exits on a failed conversion. Withdraw the
        // target before waking the copy worker, or its next offer can
        // remain pending forever. A wait timeout is not a completion.
        if (!closed && status != kIOReturnSuccess) nx769j_gc_disable();
        swap.retiredClose = closed;
        swap.result=status;
        swap.replied=mach_absolute_time();
        swap.pending=false;
        IOLockWakeup(swap.gate,&swap,false);
    }
    IOLockUnlock(swap.gate);
}

extern "C" void native_legacy_gpu_complete(void *display,int status) {
    nxCompleteOffer(display, status, false);
}

// The BGRA path shares the same single consumer and queue-head fence.
// Only cacheable buffers need maintenance after the GPU comes online.
extern "C" int nx769j_resident_copy_ready(void) {
    if (swap.input) return -1;
#if NX769J_RESIDENT_DIRECT
    if (!direct.requireGop()) return -1;
#endif
    if (!producerReady()) return -1;
    return producer.published ? 1 : 0;
}

// Only AppleCLCD's copy work loop enters this path. Keep the frame queued
// across a late GPU reply. Never reuse the source on a timed-out wait.
extern "C" bool nx769j_resident_present(IOMemoryDescriptor *memory, uint64_t stride,
                                        uintptr_t source, uintptr_t pixels, bool compositorFrame,
                                        nx769j_resident::CopyTrace *trace, uint64_t queued,
                                        IOInterruptEventSource *event) {
    if (!memory || !source || !pixels) return false;
    ProducerWake retry{};
#if NX769J_RESIDENT_DIRECT
    if (!swap.input && event && compositorFrame && queued && trace && trace->attempts == 1 &&
        direct.requested && !direct.disabled && !direct.paused && !direct.restoring &&
        direct.modeReady() && __atomic_load_n(&presentCompletions, __ATOMIC_RELAXED) >= 3)
        retry = {event, queued};
#else
    (void)event;
    (void)queued;
#endif
    // A retry of an accepted conversion waits only on that conversion.
    // Sampling the producer again would include the conversion itself.
    if (!swap.input && !producerReady(retry)) {
#if NX769J_DISPLAY_TICKET_AUDIT
        if (compositorFrame && direct.requested && !direct.disabled && !direct.restoring)
            ticketAudit.deferred(memory, source, stride, trace, queued);
#endif
        return false;
    }
    // Match R89's encoded RGhA default. Only fb-half=1 requests linear input.
    unsigned mode=2;
    PE_parse_boot_argn("fb-half",&mode,sizeof(mode));
    const bool encoded=mode!=1;
#if NX769J_RESIDENT_DIRECT
    // Method 19 cannot accept a job without both pipes. Keep an already
    // accepted writer until its matching reply, even across a mode change.
    const bool canOffer = !direct.requested || nx769j_dpu_pipe_mask() == latch::kPipeMask;
    if (!canOffer || (direct.lease >= 0 && native_legacy_refresh_hz() != 120))
        direct.pauseMode();
#else
    constexpr bool canOffer = true;
#endif
#ifdef NX769J_GOP_CLIENT_CLOSE
    if (swap.input == memory && nxGopOwner.closed()) nxRetireClosedOffer();
#endif
    if (swap.input || (canOffer && residentPresenter && compositorFrame && nx769j_gc_target())) {
        if (!swap.gate) swap.gate=IOLockAlloc();
        if (!swap.gate) return false;
        IOLockLock(swap.gate);
        if (!swap.input) {
            __atomic_store_n(&deferredStore, 0, __ATOMIC_RELEASE);
            deferredPage = nullptr;
#if NX769J_RESIDENT_DIRECT
            if (!direct.prepare(pixels)) { IOLockUnlock(swap.gate); return false; }
            swap.leaseProbe = !direct.requested && offerLeaseProbe();
#else
            swap.leaseProbe=offerLeaseProbe();
#endif
            if (trace) trace->prepared=mach_absolute_time();
            swap.input=memory;
            swap.replied=0;
            swap.retiredClose=false;
            swap.pending=true;
#ifdef NX769J_GOP_MAINLINE
            __atomic_store_n(&offerPhase, OfferPhase::Prepared, __ATOMIC_RELEASE);
#endif
            IOLockUnlock(swap.gate);
            bool accepted=native_gop_gpu_offer(residentPresenter,&swap,memory,stride,1116,2480,
                encoded ? NGP_RGBA16F_ENCODED : NGP_RGBA16F_LINEAR);
            IOLockLock(swap.gate);
            if (accepted) __atomic_add_fetch(&presentOffers, 1u, __ATOMIC_RELAXED);
            else {
#ifdef NX769J_GOP_MAINLINE
                __atomic_store_n(&offerPhase, OfferPhase::Idle, __ATOMIC_RELEASE);
#endif
#if NX769J_RESIDENT_DIRECT
                direct.cancel();
#endif
                if (swap.leaseProbe) {
                    nx769j_gc_release_slot();
                    swap.leaseProbe=false;
                }
                swap.pending=false;
                swap.result=kIOReturnNotReady;
            }
        }
        if (swap.input!=memory) { IOLockUnlock(swap.gate); return false; }
        uint64_t deadline;
        clock_interval_to_deadline(12,kMillisecondScale,&deadline);
        while (swap.pending && mach_absolute_time()<deadline)
            if (IOLockSleepDeadline(swap.gate,&swap,deadline,THREAD_ABORTSAFE)!=THREAD_AWAKENED) break;
        if (swap.pending) { IOLockUnlock(swap.gate); return false; }
        bool converted=swap.result==kIOReturnSuccess;
#if NX769J_RESIDENT_DIRECT
        // The verified close owns no conversion reply. Retire only its
        // unposted lease. Keep the FIFO head until the old scanout pages
        // reach a real edge and the original source is CPU-readable.
        if (swap.retiredClose && direct.lease >= 0 && !direct.cancelClosed()) {
            IOLockUnlock(swap.gate);
            return false;
        }
        if (direct.lease >= 0) {
            // A previous flip may have completed during this conversion.
            // Run preview and latch handling outside the offer gate.
            IOLockUnlock(swap.gate);
            direct.poll();
            IOLockLock(swap.gate);
            const auto result = direct.submit(converted, trace, queued);
            if (result == ResidentScanout::Result::Wait) { IOLockUnlock(swap.gate); return false; }
            if (result == ResidentScanout::Result::Posted) {
                // The GPU has finished reading the IOSurface. Only the
                // separate BGRA page remains pinned by the DPU.
                if (trace) trace->posted = true;
                swap.input = nullptr;
                IOLockUnlock(swap.gate);
                return true;
            }
            if (result == ResidentScanout::Result::Cpu) {
                // Never copy stale staging after a tagged completion,
                // including retries that wait for a return to GOP.
                swap.result = kIOReturnNotReady;
                converted = false;
            }
        }
        if (!direct.requireGop()) { IOLockUnlock(swap.gate); return false; }
#endif
        if (swap.leaseProbe) {
            // A failed import or 16x8 warm-up may fall back to a successful
            // staging dispatch. Only the tagged slot-0 reply owns a full page.
            const bool delivered = __atomic_load_n(&completedSlot, __ATOMIC_ACQUIRE) == 1u;
            if (converted && delivered) {
                const bool safe = swap.restoring ? confirmSplashRecovery() : probeDirectLatch(0);
                if (!safe) {
                    // Keep both the queue head and the display-owned slot.
                    // Later VSync attempts post once when idle, then only sample.
                    swap.restoring = true;
                    IOLockUnlock(swap.gate);
                    return false;
                }
                swap.restoring = false;
            }
            const int slot=nx769j_gc_release_slot();
            printf("NX769J lease probe result=%x slot=%d\n", unsigned(swap.result), slot);
            swap.leaseProbe=false;
            if (delivered) converted=false;
        }
        swap.input=nullptr;
        IOLockUnlock(swap.gate);
#if NX769J_RESIDENT_DIRECT
        // A client close can abandon a job after submission. Recheck
        // retirement before reading or releasing the original IOSurface.
        if (!converted && !producerReady()) return false;
#endif
        auto *output=nx769j_gc_target();
        if (converted && output && output->getLength()>=frameBytes && output->getBytesNoCopy()) {
            const uint64_t began=mach_absolute_time();
            memcpy(reinterpret_cast<void *>(pixels),output->getBytesNoCopy(),frameBytes);
            __asm__ volatile("dsb sy" ::: "memory");
            presentLastTicks=mach_absolute_time();
            if (trace) {
                trace->copying=began;
                trace->stored=presentLastTicks;
            }
            copyTicks+=presentLastTicks-began;
            __atomic_add_fetch(&presentCompletions, 1u, __ATOMIC_RELAXED);
            reportPresentation();
            const uint32_t copy = __atomic_load_n(&previewCopies, __ATOMIC_RELAXED) + 1;
            if (!nx769j_preview_mini(static_cast<const uint32_t *>(output->getBytesNoCopy()),
                                     copy, presentLastTicks)) {
                deferredPage = static_cast<const uint32_t *>(output->getBytesNoCopy());
                deferredCopy = copy;
                __atomic_store_n(&deferredStore, presentLastTicks, __ATOMIC_RELEASE);
            }
            samplePreview(pixels);
            return true;
        }
    }
    // Before the worker opens, convert without FP instructions using the
    // same thresholds as the legacy GopFramebuffer path. Exclude CPU frames
    // from the GPU rate.
#if NX769J_RESIDENT_DIRECT
    if (!direct.requireGop()) return false;
#endif
    __atomic_store_n(&deferredStore, 0, __ATOMIC_RELEASE);
    static uint8_t table[32768];
    static bool built;
    if (!built) {
        const uint16_t *limits=encoded ? native_half::kEncoded : native_half::kLinear;
        unsigned code=0;
        for (unsigned bits=0;bits<=0x7c00;++bits) {
            while (code<255 && bits>=limits[code]) ++code;
            table[bits]=uint8_t(code);
        }
        built=true;
    }
    // Only the CPU fallback reads the RGhA mapping. The worker's imported
    // staging buffer already receives device-write maintenance at retirement.
    uint64_t span = 0;
    if (!Nx769jHalfCopy::checkedEnd(stride,2480,1116u*8u,memory->getLength(),span) ||
        span > UINT32_MAX) return false;
    if (producer.published && OSDynamicCast(IOBufferMemoryDescriptor,memory))
        flush_dcache64(addr64_t(source),unsigned(span),false);
    if (!Nx769jHalfCopy::convert(reinterpret_cast<volatile void *>(pixels),frameBytes,4464,
            reinterpret_cast<const void *>(source),span,stride,1116,2480,table)) return false;
    ++cpuFrames;
    __asm__ volatile("dsb sy" ::: "memory");
    samplePreview(pixels);
    return true;
}
