"""Check Resident fences, RGhA mode and CPU fallback with a mock GPU."""
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

DISPLAY = Path(__file__).resolve().parents[1] / "package/display"
SCANOUT = DISPLAY.parents[1] / "patches/nativemetal/ios27/main-24d15979/0005-nx769j-scanout.patch"

STUBS = r"""
#include "Nx769jResidentFence.h"
#include "Nx769jCopyTrace.h"
#include "Nx769jHalfCopy.h"
#include "NxNativeHalfCodes.h"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
using addr64_t = uintptr_t;
using IOService = int;
using IOLock = int;
constexpr unsigned frameBytes = 4464*2480, stride = 8960;
struct IOMemoryDescriptor {
    std::vector<uint8_t> data;
    size_t getLength() { return data.size(); }
    void *getBytesNoCopy() { return data.data(); }
};
#define OSDynamicCast(type, object) (object)
IOMemoryDescriptor staging;
static unsigned disables;
void nx769j_gc_disable() { ++disables; }
static bool ownerEnded;
IOMemoryDescriptor *nx769j_gc_target() { return disables || ownerEnded ? nullptr : &staging; }
enum { kMicrosecondScale, kMillisecondScale, THREAD_ABORTSAFE, THREAD_TIMED_OUT,
       THREAD_AWAKENED, kIOReturnNotReady };
enum { NGP_RGBA16F_LINEAR = 2, NGP_RGBA16F_ENCODED = 3 };
static const char *halfArg;
static int expectedFormat;
constexpr int kIOReturnSuccess = 0;
static int gate;
static unsigned state, submitted, retired, idleFence, queries, sleeps, offers;
static unsigned completedSlot, latches, releases, cacheOps;
#if NX769J_RESIDENT_DIRECT
static unsigned reservedSlot, askedSlot, slotBusy, directOff;
static uint64_t issuedSequence;
#endif
static bool lease;
static IOLock gates[3];
static unsigned allocated, wakes;
static IOLock *IOLockAlloc() { assert(allocated < 3); return &gates[allocated++]; }
static void IOLockFree(IOLock *) { assert(false); }
static void IOLockLock(IOLock *lock) {
    for (int held : gates) assert(!held); // No nested blocking acquisition.
    *lock = 1;
}
static bool IOLockTryLock(IOLock *lock) {
    if (*lock) return false;
    *lock = 1;
    return true;
}
static void IOLockUnlock(IOLock *lock) { assert(*lock); *lock = 0; }
static void IOLockWakeup(IOLock *lock, void *, bool) { assert(*lock); ++wakes; }
#include "Nx769jFenceWake.inc"
struct IOInterruptEventSource {
    unsigned events = 0;
    void interruptOccurred(void *, void *, int) {
        assert(nxWakeLock && *nxWakeLock &&
               (nxWakeState == NxFencePosted || nxWakeState == NxUnlockPosted));
        ++events;
    }
};
static unsigned retireOnQuery, unlockOnQuery;
enum Scenario { Timeout, Early, Completion, Wrong, Premature, Dropped, Unlock,
                Interrupted, Moving, Stalled, Poisoned };
static Scenario scenario;
static std::vector<unsigned> intervals;
static void clock_interval_to_deadline(int us, int scale, uint64_t *t) {
    if (scale == kMicrosecondScale) intervals.push_back(unsigned(us));
    *t = 100;
}
static uint64_t ticks = 1;
static uint64_t mach_absolute_time() { return ticks; }
static int IOLockSleepDeadline(IOLock *lock, void *, uint64_t deadline, int) {
    assert(*lock && deadline == 100);
    ++sleeps;
    if (scenario == Dropped) {
        nx769j_display_progress(submitted); // Gate contention loses only a hint.
        retired = submitted;
        return THREAD_TIMED_OUT;
    }
    const unsigned before = wakes;
    IOLockUnlock(lock);
    switch (scenario) {
    case Completion: retired = submitted; nx769j_display_progress(submitted); break;
    case Wrong: nx769j_display_progress(submitted-1); nx769j_display_progress(0); break;
    case Premature: nx769j_display_progress(submitted); break;
    case Unlock: state = 2; retired = submitted; nx769j_display_progress(0); break;
    case Moving: ++retired; break;
    case Stalled: if (sleeps == 1) ++retired; break;
    case Poisoned: ++retired; if (sleeps == 4) state = 3; break;
    default: break;
    }
    IOLockLock(lock);
    if (scenario == Interrupted) return -1;
    return before != wakes ? THREAD_AWAKENED : THREAD_TIMED_OUT;
}
static bool native_adreno_fences_detail(uint32_t *s, uint32_t *r, uint32_t *d) {
    for (int held : gates) assert(!held);
    if (++queries == unlockOnQuery) {
        state = 2;
        nx769j_display_progress(0);
    }
    if (queries == retireOnQuery) {
        retired = submitted;
        nx769j_display_progress(submitted);
    }
    *s = submitted; *r = retired; d[2] = state;
    if (scenario == Early && nxWakeState == NxAwaitFence) {
        // The callback lands after sampling the old prefix but before sleep.
        retired = submitted;
        nx769j_display_progress(submitted);
    }
    return state == 2;
}
static bool nx769j_display_idle(uint32_t *r) { *r = idleFence; return idleFence != 0; }
static bool offerLeaseProbe() { return lease; }
static bool late, recovered;
static unsigned recoveryChecks;
static bool probeDirectLatch(unsigned slot) {
    assert(slot == 0 && completedSlot == 1);
    ++latches;
    return !late;
}
static bool confirmSplashRecovery() {
    assert(late && completedSlot == 1);
    ++recoveryChecks;
    return recovered;
}
static int nx769j_gc_release_slot() {
    ++releases;
    int slot = int(completedSlot)-1;
#if NX769J_RESIDENT_DIRECT
    if (completedSlot != reservedSlot) slot = -1;
    reservedSlot = askedSlot = 0;
    issuedSequence = 0;
#endif
    completedSlot = 0;
    return slot;
}
static bool acceptOffer = true;
static bool native_gop_gpu_offer(IOService *, void *, IOMemoryDescriptor *, uint64_t, int, int, int format) {
    assert(format == expectedFormat);
    ++offers;
    return acceptOffer;
}
static void PE_parse_boot_argn(const char *name, unsigned *value, size_t length) {
    assert(!strcmp(name, "fb-half") && length == sizeof(*value));
    if (halfArg) *value = unsigned(std::strtoul(halfArg, nullptr, 10));
}
static unsigned panelHz = 120;
static unsigned native_legacy_refresh_hz() { return panelHz; }
static void absolutetime_to_nanoseconds(uint64_t ticks, uint64_t *ns) { *ns = ticks; }
static void nx769j_preview_copy(const volatile uint32_t *, int, int, unsigned, int) {}
static bool nx769j_preview_mini(const uint32_t *, uint32_t, uint64_t) { return false; }
static void flush_dcache64(addr64_t, unsigned bytes, int) {
    assert(bytes == 2479*stride + 1116*8);
    ++cacheOps;
}
"""

CASES = r"""
int main(int argc, char **argv) {
    halfArg = argc > 1 ? argv[1] : nullptr;
    const bool linear = halfArg && !strcmp(halfArg, "1");
    expectedFormat = linear ? NGP_RGBA16F_LINEAR : NGP_RGBA16F_ENCODED;
    // Once published, an unavailable provider can never authorize a read.
    assert(producerReady());
    state = 1;
    assert(!producerReady() && sleeps == 4);
    state = 0;
    assert(!producerReady());
    state = 3; idleFence = 42;
    assert(!producerReady());
    state = 1;
    assert(producerReady());
    state = 2; submitted = UINT32_MAX; retired = UINT32_MAX-1;
    assert(!producerReady());
    state = 1; idleFence = UINT32_MAX-1;
    assert(!producerReady());
    state = 2; submitted = 4; retired = 1;
    assert(producerReady());
    auto exercise = [](Scenario how, unsigned target, unsigned prefix, bool expected,
                       unsigned expectedSleeps, unsigned expectedWakes, unsigned rounds) {
        producer = {};
        scenario = how;
        state = how == Unlock ? 1 : 2;
        submitted = target;
        retired = prefix;
        idleFence = sleeps = wakes = 0;
        intervals.clear();
        assert(producerReady() == expected);
        assert(sleeps == expectedSleeps && wakes == expectedWakes);
        assert(intervals.size() == rounds);
        for (unsigned i = 0; i < rounds; ++i) assert(intervals[i] == (i < 4 ? 150u : 400u));
        assert(nxWakeState == NxOff && producer.captured == !expected);
        nx769j_display_progress(target);
        assert(wakes == expectedWakes);
        for (int held : gates) assert(!held);
    };
    exercise(Early, 9, 7, true, 0, 1, 1);
    exercise(Completion, 9, 7, true, 1, 1, 1);
    exercise(Wrong, 9, 7, false, 4, 0, 4);
    exercise(Premature, 9, 7, false, 8, 4, 4);
    exercise(Dropped, 9, 7, true, 1, 0, 1);
    exercise(Unlock, 9, 7, true, 1, 1, 1);
    exercise(Interrupted, 9, 7, false, 1, 0, 1);
    exercise(Stalled, 9, 7, false, 5, 0, 5);
    exercise(Moving, 20, 7, false, 6, 0, 6);
    exercise(Moving, 3, UINT32_MAX-2, true, 6, 0, 6);
    exercise(Poisoned, 20, 7, false, 4, 0, 4);
    scenario = Timeout;
    state = 2;
    producer = {};
    // Work submitted after SwapEnd but before the first copy check
    // is part of the snapshot. Never release while it is outstanding.
    submitted = 99; retired = 4;
    assert(nx769j_resident_copy_ready() < 0);
    submitted = 103; retired = 99;
    assert(nx769j_resident_copy_ready() == 1);
    residentPresenter = &gate;
    IOMemoryDescriptor source;
    source.data.resize(2480*stride);
    const uint16_t pixels[][4] = {
        {0, 0, 0, 0x3c00},
        {0x3800, 0x3400, 0x3000, 0x3c00},  // 0.5, 0.25, 0.125, 1.0
        {0x3c00, 0x3c00, 0x3c00, 0x3c00},
    };
    memcpy(source.data.data(), pixels, sizeof(pixels));
    staging.data.resize(frameBytes, 0x5a);
    std::vector<uint8_t> panel(frameBytes, 0xcc);
    const auto checkPixels = [&]() {
        uint32_t words[3];
        memcpy(words, panel.data(), sizeof(words));
        assert(words[0] == 0xff000000u && words[2] == 0xffffffffu);
        assert(words[1] == (linear ? 0xffbc8963u : 0xff804020u));
    };
    nx769j_resident::CopyTrace trace{};
    const auto present = [&]() {
        trace.begin(mach_absolute_time());
        return nx769j_resident_present(&source, stride, uintptr_t(source.data.data()),
                                         uintptr_t(panel.data()), true, &trace, 1, nullptr);
    };
    submitted = 99; retired = 98;
    assert(!present() && !offers && !previewCopies && panel.front() == 0xcc);
    assert(!trace.prepared && !trace.valid(1));
    submitted = 101; retired = 99;
    assert(!present() && offers == 1 && swap.pending);
    const auto before = queries;
    assert(nx769j_resident_copy_ready() < 0 && queries == before);
    assert(!present() && offers == 1 && queries == before && !previewCopies);
    assert(trace.prepared == 1 && !trace.stored);
    native_legacy_gpu_complete(&swap, 0);
    assert(present() && offers == 1 && queries == before && panel == staging.data);
    assert(!latches && !cacheOps && presentCompletions == 1);
    assert(nx769j_mini_pending() == trace.stored && deferredCopy == 1);
    uint32_t number = 0;
    auto sample = [](unsigned y, const uint32_t *pixels) {
        assert(y == 17 && pixels == staging.getBytesNoCopy());
        assert(*swap.gate);
    };
    assert(nx769j_mini_read(trace.stored, &number, 17, sample) && number == 1);
    IOLockLock(swap.gate);
    assert(!nx769j_mini_read(trace.stored, &number, 17, sample));
    IOLockUnlock(swap.gate);
    assert(trace.attempts == 4 && trace.valid(1) && !trace.valid(2));
    trace = {};

    // Import failure after reservation may still have filled staging.
    lease = true; retired = submitted;
    assert(!present());
    assert(!nx769j_mini_pending() && !nx769j_mini_read(1, &number, 17, sample));
    native_legacy_gpu_complete(&swap, 0);
    assert(!nx769j_mini_pending());
    assert(present() && !latches && releases == 1 && presentCompletions == 2);
    assert(nx769j_mini_pending() == trace.stored && deferredCopy == 2);
    assert(trace.valid(1));
    trace = {};
    assert(!present());
    completedSlot = 1;
    native_legacy_gpu_complete(&swap, 0);
    late = linear;
    if (late) {
        const auto stored = previewCopies;
        assert(!present() && swap.restoring && swap.input == &source);
        assert(latches == 1 && !recoveryChecks && releases == 1 && !cpuFrames);
        assert(nx769j_resident_copy_ready() < 0);
        assert(!present() && latches == 1 && recoveryChecks == 1);
        assert(completedSlot == 1 && releases == 1 && previewCopies == stored);
        assert(offers == 3 && !cpuFrames && !cacheOps && panel == staging.data);
        recovered = true;
    }
    assert(present() && latches == 1 && releases == 2 && cpuFrames == 1);
    assert(!swap.restoring && !swap.input && recoveryChecks == (late ? 2u : 0u));
    assert(!nx769j_mini_pending());
    assert(!trace.valid(1));
    assert(cacheOps == 1 && panel.front() == 0 && panel.back() == 255);
    checkPixels();
    assert(!present());
    native_legacy_gpu_complete(nullptr, 14);
    assert(!disables && swap.pending);
    native_legacy_gpu_complete(&swap, 14);
    assert(present() && latches == 1 && releases == 3 && cpuFrames == 2);
    checkPixels();
    assert(offers == 4 && previewCopies == 4 && presentCompletions == 2);
    // A terminal result stops NativeGopScanout::serve. A second offer
    // would wait forever for the worker that just exited.
    assert(disables == 1);
    native_legacy_gpu_complete(&swap, 14);
    assert(disables == 1 && present());
    assert(!swap.pending && offers == 4 && previewCopies == 5 && cpuFrames == 3);
    checkPixels();
}
"""


DIRECT = r"""
#include "Nx769jDirectLatch.h"
using namespace nx769j_direct_latch;
constexpr uint64_t slotBase = kSlot0, slotStep = 0xa90000;
static uint32_t regs[kMdssBytes / 4];
static std::vector<uint32_t> pages[3];
static unsigned pipeMask = 3, reservations, preSamples, postSamples;
static bool badMap, refuse;
struct IOMemoryMap {
    uintptr_t ptr, pa, size;
    uint64_t getPhysicalAddress() { return pa; }
    uint64_t getLength() { return size; }
    uintptr_t getVirtualAddress() { return ptr; }
    void release() { assert(badMap); }
};
#define OSSafeReleaseNULL(p) do { if (p) { (p)->release(); (p)=nullptr; } } while (0)
static IOMemoryMap mdss{uintptr_t(regs),0x0ae00000,kMdssBytes}, maps[3];
static IOMemoryMap *mapDevice(uint32_t base, uint32_t size) {
    if (base==mdss.pa) { assert(size==mdss.size); return &mdss; }
    // Reject MMIO mismatches before subtracting the first slot address.
    if (base < slotBase || base >= slotBase + 3 * slotStep) return nullptr;
    const auto slot = (base - slotBase) / slotStep;
    assert(slot < 3 && base == slotBase + slot*slotStep && size == frameBytes);
    pages[slot].resize(size / 4, 0x11111111u * (slot+1));
    maps[slot] = {uintptr_t(pages[slot].data()), base + unsigned(badMap), size};
    return &maps[slot];
}
static unsigned nx769j_dpu_pipe_mask() { return pipeMask; }
static bool nx769j_gc_reserve(unsigned slot) {
    assert(slot < 3 && !completedSlot && !reservedSlot && !askedSlot && !issuedSequence);
    assert(regs[(kVig0 + 0x14)/4] != slotBase + slot*slotStep);
    assert(regs[(kVig1 + 0x14)/4] != slotBase + slot*slotStep);
    if (refuse) return false;
    reservedSlot = askedSlot = slot+1;
    issuedSequence = offers+1;
    ++reservations;
    return true;
}
static void nx769j_check_pixels(unsigned slot, const volatile uint32_t *p, bool latched) {
    assert(slot < 3 && p == pages[slot].data());
    if (latched) ++postSamples; else ++preSamples;
}
"""

AUDIT_STUBS = r"""
#include "../gpu/Nx769jDisplayFence.h"
using IOBufferMemoryDescriptor = IOMemoryDescriptor;
static unsigned seen, scratchFrees, scratchAllocations;
static bool failScratch, overBudget, retiredDuringQuery;
static void *IOMallocZeroData(size_t bytes) {
    assert(bytes == 65536 && !scratchAllocations++);
    return failScratch ? nullptr : std::calloc(1, bytes);
}
static void IOFreeData(void *address, size_t bytes) {
    assert(bytes == 65536 && address && !scratchFrees++);
    std::free(address);
}
extern "C" bool nx769j_surface_ticket(IOMemoryDescriptor *memory, uint64_t *scratch,
                                      uint32_t target, uint32_t *writer) {
    for (int held : gates) assert(!held);
    assert(nxWakeState == NxOff && sleeps == 4 && intervals == std::vector<unsigned>(4, 150));
    assert(target == submitted && submitted-retired == 1 && memory->getLength() == 8960*2480);
    scratch[8191] = target;
    ticks += overBudget ? 1000000 : 30000;
    if (retiredDuringQuery) retired = target;
    ++seen;
    *writer = seen == 1 ? 0 : target;
    return seen != 3;
}
"""

AUDIT_CASES = r"""
int main(int argc, char **argv) {
    assert(argc == 2);
    const int mode = std::atoi(argv[1]);
    failScratch = mode == 1;
    overBudget = mode == 2;
    retiredDuringQuery = mode == 3;
    direct.requested = true;
    residentPresenter = &gate;
    expectedFormat = NGP_RGBA16F_ENCODED;
    ticketAudit.start();
    IOMemoryDescriptor input;
    input.data.resize(2480*stride);
    nx769j_resident::CopyTrace trace{};
    auto defer = [&](uint64_t queued, unsigned attempt, bool compositor, unsigned pitch, unsigned skew) {
        ticks = 1;
        trace = {}; trace.attempts = attempt;
        sleeps = 0; intervals.clear();
        const auto oldQueries = queries;
        assert(!nx769j_resident_present(&input,pitch,uintptr_t(input.data.data())+skew,
                                        uintptr_t(&gate),compositor,&trace,queued,nullptr));
        assert(!swap.input && !offers && !reservations && !latches && !trace.prepared);
        assert(sleeps == 4 && queries-oldQueries == 9 && nxWakeState == NxOff);
    };
    scenario = Timeout;
    state = 2; submitted = 31; retired = 30;
    defer(1,1,false,stride,0);
    defer(1,1,true,stride+8,0);
    defer(1,1,true,stride,8);
    defer(0,1,true,stride,0);
    defer(1,2,true,stride,0);
    input.data.resize(2480*stride-1);
    defer(1,1,true,stride,0);
    input.data.resize(2480*stride);
    retired = 29;
    defer(1,1,true,stride,0);
    state = 3;
    defer(1,1,true,stride,0);
    state = 2; submitted = 32; retired = 30;
    defer(1,1,true,stride,0); // target 31 is still frozen
    assert(!seen);
    producer = {};
    submitted = 31; retired = 30;
    for (unsigned i=1; i<=18; ++i) {
        producer = {};
        retired = submitted - 1;
        defer(i,1,true,stride,0);
        assert(producer.captured && producer.target == submitted);
        if (retiredDuringQuery) {
            assert(retired == submitted && !offers);
            assert(producerReady()); // only the normal retry may decide ready
            break;
        }
        const auto calls = seen;
        defer(i,2,true,stride,0);
        assert(calls == seen);
        ++submitted;
    }
    assert(seen == (failScratch ? 0u : (overBudget || retiredDuringQuery) ? 1u : 16u));
    assert(scratchAllocations == 1 && scratchFrees == unsigned(!failScratch && !retiredDuringQuery));
}
"""

DIRECT_CASES = r"""
enum Case { Stream, Missing, WrongSlot, Failed, Slow, FirstSlow, LowRate, SinglePipe, Unowned,
            Mapping, Refused, Rejected, Blackout, ModeChange, LateTag, Reverted, Inconsistent,
            ThirdWriting, ThirdTagged, ThirdTimeout, StaleReservation, StaleAsked, StaleCompletion,
            StaleSequence, MapperBusy, MapOff, RearmOwnership, ModeAgain, OtherGop, CachedMap,
            LostReservation, PausedFront, PausedPending, RearmRefused, CachedPage,
            FirstWriter, PausedBadReply, RearmFence,
            ProducerHint, ProducerEarly, ProducerPoison, ProducerTick, ProducerMode,
            ProducerArmRace, ProducerDropped, ProducerInterrupted,
            ClosedNoDelivery, ClosedDelivered, ClosedThird, OrdinaryAbort, ClosedBadReserve,
            ClosedBadAsked, ClosedBusy, ClosedCompleted, ClosedIssued, ClosedFront, ClosedPending,
            BusyUnknown, BusyRace, BusyToFence, BusyTwice, BusyError, BusyTick, BusyAfterFence };
using Action = nx769j_resident::FlipAction;
static unsigned continuations;
static void edge() {
    ++regs[kMdpFrame/4]; ++regs[kIntfFrame/4]; regs[kFlush/4] = 0;
    ticks += 8333000;
    if (nx769j_resident_flip_poll() == Action::Resume) ++continuations;
}
int main(int argc, char **argv) {
    assert(argc == 2);
    const auto mode = Case(std::atoi(argv[1]));
    regs[kAutoRefresh/4] = 0x80000001u;
    regs[kMdpFrame/4] = 42;
    regs[kIntfFrame/4] = 21;
    auto &left = regs[(kVig0 + 0x14)/4], &right = regs[(kVig1 + 0x14)/4];
    auto &flush = regs[kFlush/4], &pitch = regs[(kVig1 + 0x24)/4];
    left = right = kSplash;
    pitch = regs[(kVig0 + 0x24)/4] = kStride;
    ticks = 100000000;
    expectedFormat = NGP_RGBA16F_ENCODED;
    state = 2; submitted = retired = 23;
    residentPresenter = &gate;
    IOMemoryDescriptor source;
    source.data.resize(2480*stride);
    staging.data.resize(frameBytes, 0x5a);
    std::vector<uint8_t> panel(frameBytes, 0xcc);
    const auto gop = uintptr_t(panel.data());
    IOInterruptEventSource event;
    nx769j_resident::CopyTrace trace{};
    uint64_t queued = 0;
    auto present = [&](bool compositor = true) {
        if (!swap.input && !trace.attempts) queued = ticks;
        trace.begin(ticks += 3000);
        bool result = nx769j_resident_present(&source, stride, uintptr_t(source.data.data()),
                                               gop, compositor, &trace, queued, &event);
        if (result) trace = {};
        return result;
    };
    auto reply = [&](int slot, int status = 0) {
        assert(swap.pending && swap.input == &source);
        issuedSequence = 0;
        completedSlot = unsigned(slot+1);
        ticks += 3500000;
        native_legacy_gpu_complete(&swap, status);
    };
    auto reserve = [&](int slot) {
        const auto old = offers;
        assert(!present() && offers == old + 1 && swap.pending && !swap.leaseProbe);
        assert(direct.lease == slot && !nx769j_mini_pending());
        if (slot >= 0) assert(slot != direct.pending && slot != direct.front);
    };
    auto post = [&](int slot) {
        reserve(slot);
        reply(slot);
        assert(present() && !swap.input && direct.lease < 0);
        assert(direct.pending == slot && left == right && left == direct.address(slot));
        assert(flush == kPipeMask && nx769j_resident_flip_pending());
        assert(!nx769j_resident_capture(gop) && !nx769j_mini_pending());
    };
    auto shown = [&](int slot) {
        assert(direct.front == slot && direct.pending < 0 && !direct.restoring);
        assert(!nx769j_resident_recheck_pending());
        assert(!nx769j_resident_flip_pending() && nx769j_resident_capture(gop) == direct.pixels(slot));
    };
    // A few normal conversions prove that the worker is ready.
    direct.requested = true;
    presentCompletions = 2;
    reserve(-1); reply(-1); assert(present());
    assert(presentCompletions == 3 && panel == staging.data && !reservations);
    assert(nx769j_resident_capture(gop) == gop);
    auto stage = [&] {
        reserve(-1); reply(-1); assert(present() && panel == staging.data);
    };
    if (mode >= BusyUnknown) {
        post(0); edge(); shown(0);
        post(1);
        const unsigned held = releases, before = offers;
        ++submitted;
        if (mode != BusyAfterFence) state = 1;
        if (mode == BusyRace || mode == BusyToFence) unlockOnQuery = queries + 6;
        if (mode == BusyRace) {
            retired = submitted;
            reserve(2);
            assert(event.events == 1 && !producerWake.event && nxWakeState == NxOff);
        } else {
            assert(!present() && producerWake.queued == queued && !swap.input);
            if (mode == BusyAfterFence) {
                assert(producer.captured && producer.target == 24);
                state = 1;
                nx769j_display_progress(24);
                assert(!nx769j_resident_producer_retry(&event));
                assert(producerWake.unlock && nxWakeState == NxAwaitUnlock);
            }
            if (mode == BusyToFence) {
                assert(producer.captured && producer.target == 24 && nxWakeState == NxAwaitFence);
                assert(!nx769j_resident_producer_retry(&event));
            } else {
                assert(nxWakeState == NxAwaitUnlock);
            }
            assert(direct.front == 0 && direct.pending == 1 && direct.lease < 0);
            assert(offers == before && releases == held);
            state = mode == BusyTwice ? 1 : mode == BusyError ? 3 : 2;
            retired = 24;
            if (mode == BusyAfterFence) submitted = 28;
            if (mode != BusyTick) {
                nx769j_display_progress(mode == BusyToFence ? 24 : 0);
                const auto retry = nx769j_resident_producer_retry(&event);
                assert(retry == ((state == 2) ? queued : 0));
                assert(nxWakeState == NxOff && !producerWake.event && offers == before);
                assert(!nx769j_resident_producer_retry(&event));
            }
            state = 2;
            reserve(2);
        }
        const auto count = event.events;
        nx769j_display_progress(0);
        assert(event.events == count && !nx769j_resident_producer_retry(&event));
        assert(offers == before + 1 && releases == held && direct.front == 0 && direct.pending == 1);
        return 0;
    }
    if (mode >= ClosedNoDelivery) {
        post(0); edge(); shown(0);
        if (mode == ClosedThird || mode == ClosedPending) post(1);
        const int slot = direct.pending < 0 ? 1 : 2;
        reserve(slot);
        const auto saved = releases, submittedPosts = direct.posted;
        issuedSequence = 0;
        if (mode == ClosedNoDelivery) askedSlot = 0;
        if (mode == ClosedBadReserve) reservedSlot = 1;
        if (mode == ClosedBadAsked) askedSlot = 3;
        if (mode == ClosedBusy) slotBusy = 1;
        if (mode == ClosedCompleted) completedSlot = slot + 1;
        if (mode == ClosedIssued) issuedSequence = 7;
        if (mode == ClosedFront) direct.front = slot;
        if (mode == ClosedPending) direct.pending = slot;
        ownerEnded = true;
        // A generic abort can have the same status as a verified close.
        // Only the latter supplies cancellation proof to the copy worker.
        if (mode == OrdinaryAbort) native_legacy_gpu_complete(&swap, -2);
        else nxCompleteOffer(&swap, -2, true);
        assert(swap.retiredClose == (mode != OrdinaryAbort) && !swap.pending);
        assert(!present() && swap.input == &source && !cpuFrames && !cacheOps);
        assert(direct.posted == submittedPosts && direct.confirmed == 1);
        if (mode >= ClosedBadReserve) {
            assert(direct.disabled && !direct.restoring && direct.lease == slot);
            assert(releases == saved && reservedSlot && !disables);
            return 0;
        }
        assert(direct.disabled == (mode == OrdinaryAbort));
        assert(disables == unsigned(mode == OrdinaryAbort));
        assert(direct.lease < 0 && !reservedSlot && !issuedSequence && releases == saved + 1);
        if (mode == ClosedThird) {
            assert(direct.front == 0 && direct.pending == 1 && !direct.restoring);
            edge(); shown(1);
            assert(!present() && direct.confirmed == 2 && swap.input == &source);
        }
        assert(direct.restoring && direct.front == (mode == ClosedThird ? 1 : 0));
        assert(flush == kPipeMask && left == kSplash && right == kSplash);
        assert(!present() && swap.input == &source && !cpuFrames);
        edge(); shown(-1);
        ++submitted;
        assert(!present() && !swap.input && !cpuFrames && !cacheOps);
        retired = submitted;
        const auto priorOffers = offers;
        assert(present() && cpuFrames == 1 && cacheOps == 1 && offers == priorOffers);
        assert(panel.front() == 0 && panel.back() == 255 && direct.posted == submittedPosts);
        return 0;
    }
    if (mode >= ProducerHint) {
        post(0); edge(); shown(0);
        post(1); // page 0 remains live while page 1 waits for a hardware edge
        const unsigned before = offers, held = releases;
        ++submitted;
        if (mode == ProducerInterrupted) {
            ticks = 1; trace.attempts = 1;
            scenario = Interrupted;
            assert(!nx769j_resident_present(&source,stride,uintptr_t(source.data.data()),
                                            gop,true,&trace,1,&event));
            assert(nxWakeState == NxOff && !event.events && !producerWake.event && !swap.input);
            return 0;
        }
        if (mode == ProducerArmRace) {
            // No sleep in this clock model. Retire in the post-arm query.
            retireOnQuery = queries + 6;
            reserve(2);
            assert(event.events == 1 && !producer.captured && nxWakeState == NxOff);
            assert(!nx769j_resident_producer_retry(&event));
        } else {
            assert(!present() && producer.captured && producer.target == 24);
            assert(offers == before && nxWakeState == NxAwaitFence && !swap.input);
            assert(direct.front == 0 && direct.pending == 1 && direct.lease < 0);
            nx769j_display_progress(0);
            nx769j_display_progress(23);
            assert(!event.events && !nx769j_resident_producer_retry(&event));
            submitted = 27; // later submissions cannot move the original target
            if (mode != ProducerEarly) retired = 24;
            if (mode == ProducerPoison) state = 3;
            if (mode == ProducerMode) panelHz = 60;
            if (mode == ProducerDropped) {
                IOLockLock(nxWakeLock);
                nx769j_display_progress(24);
                IOLockUnlock(nxWakeLock);
                assert(!event.events && !nx769j_resident_producer_retry(&event));
            } else if (mode != ProducerTick) {
                const auto checks = queries;
                nx769j_display_progress(24);
                nx769j_display_progress(27);
                assert(event.events == 1 && checks == queries && releases == held && offers == before);
                IOInterruptEventSource other;
                assert(!nx769j_resident_producer_retry(&other));
                const auto retry = nx769j_resident_producer_retry(&event);
                assert(retry == (mode == ProducerHint ? queued : 0));
                assert(!nx769j_resident_producer_retry(&event) && producer.captured);
                assert(nxWakeState == NxOff && !producerWake.event && !swap.input);
                if (mode == ProducerEarly || mode == ProducerPoison) {
                    assert(!present() && !producerWake.event && !swap.input && offers == before);
                    state = 2; retired = 24;
                }
                panelHz = 120;
            }
            reserve(2);
            const auto signals = event.events;
            nx769j_display_progress(27);
            assert(event.events == signals && !nx769j_resident_producer_retry(&event));
        }
        // The wake only allowed the third conversion. No previous display
        // page can be reused until the physical counter actually advances.
        assert(!producerWake.event && nxWakeState == NxOff && offers == before + 1);
        reply(2); assert(!present() && direct.lease == 2 && releases == held);
        assert(direct.front == 0 && direct.pending == 1 && direct.confirmed == 1);
        edge(); assert(continuations == 1 && present() && !swap.input);
        assert(direct.front == 1 && direct.pending == 2 && releases == held + 1);
        edge(); shown(2);
        assert(direct.confirmed == 3 && !cpuFrames && !direct.disabled);
        return 0;
    }
    auto resume = [&](int slot) {
        assert(direct.paused && !direct.disabled && direct.front < 0 && direct.pending < 0);
        panelHz = 120; pipeMask = kPipeMask;
        const unsigned before = reservations;
        stage(); stage(); // No frame progress. An extra offer proves nothing.
        assert(direct.paused && !flush && reservations == before);
        edge();
        post(slot);
        assert(!direct.paused && !direct.disabled && reservations == before+1);
        edge(); shown(slot);
    };
    if (mode == FirstWriter || mode == PausedBadReply) {
        reserve(0); panelHz = 60;
        assert(!present() && swap.pending && direct.paused && direct.lease == 0);
        assert(!releases && !flush && left == kSplash);
        panelHz = 120;
        reply(mode == FirstWriter ? 0 : 1);
        assert(present() && cpuFrames == 1 && releases == 1 && !direct.posted);
        if (mode == FirstWriter) resume(0);
        else { edge(); stage(); assert(direct.disabled && !direct.paused && reservations == 1); }
        return 0;
    }
    if (mode == RearmFence) {
        panelHz = 60; stage();
        panelHz = 120; ++submitted;
        const auto before = offers;
        assert(!present() && offers == before && !direct.resumeProof.posted);
        assert(!reservations && direct.paused && !swap.input);
        retired = submitted; resume(0);
        return 0;
    }
    if (mode >= StaleReservation && mode <= CachedMap) {
        panelHz = 60; stage();
        panelHz = 120; stage();
        assert(direct.paused && direct.resumeProof.posted && !reservations);
        edge();
        if (mode == ModeAgain) {
            pipeMask = 1;
            assert(present() && cpuFrames == 1 && !direct.resumeProof.posted);
            pipeMask = 3; stage();
            regs[kAutoRefresh/4] = 0;
            edge(); stage(); // A new counter needs its own baseline.
            assert(!reservations && direct.paused);
            edge(); post(0); edge(); shown(0);
            return 0;
        }
        if (mode == OtherGop) {
            assert(direct.prepare(gop+4) && direct.disabled);
        } else {
            if (mode == StaleReservation) reservedSlot = 1;
            if (mode == StaleAsked) askedSlot = 1;
            if (mode == StaleCompletion) completedSlot = 1;
            if (mode == StaleSequence) issuedSequence = 17;
            if (mode == MapperBusy) slotBusy = 1;
            if (mode == MapOff) directOff = 1;
            if (mode == CachedMap) { badMap = true; mdss.size = 4; }
            if (mode == RearmOwnership) { ++pitch; stage(); stage(); }
            stage();
        }
        reservedSlot = askedSlot = completedSlot = slotBusy = directOff = 0;
        issuedSequence = 0; badMap = false; mdss.size = kMdssBytes; pitch = kStride;
        assert(direct.disabled && !direct.paused);
        edge(); stage();
        assert(!reservations && !flush && !direct.posted);
        return 0;
    }
    if (mode == LowRate || mode == SinglePipe || mode == Unowned || mode == Mapping || mode == Refused) {
        if (mode == LowRate) panelHz = 60;
        if (mode == SinglePipe) pipeMask = 1;
        if (mode == Mapping) badMap = true;
        if (mode == Refused) refuse = true;
        if (mode == Unowned) {
            right = 0x12340000;
            assert(!present() && !present() && !swap.input && !reservations);
        }
        if (mode == LowRate || mode == SinglePipe) {
            if (mode == LowRate) stage();
            else assert(present() && !swap.input && cpuFrames == 1);
            assert(!reservations && !flush && left == kSplash && !direct.posted);
            resume(0);
            return 0;
        }
        stage();
        assert(!reservations && direct.disabled && !flush && left == kSplash && !direct.posted);
        assert(presentCompletions == 4 && panel == staging.data);
        badMap = refuse = false; right = left;
        panelHz = 60; stage(); panelHz = 120; edge(); stage();
        assert(!reservations && direct.disabled && !direct.paused);
        return 0;
    }
    if (mode == Rejected) {
        acceptOffer = false;
        assert(present() && !swap.input && releases == 1 && cpuFrames == 1);
        assert(direct.lease < 0 && !flush && !direct.posted);
        return 0;
    }
    post(0);
    assert(!direct.confirmed && !direct.restoring && !cpuFrames && panel == staging.data);
    if (mode == FirstSlow) {
        ticks += 50000000;
        nx769j_resident_flip_poll();
        assert(direct.disabled && direct.restoring && !direct.proof.posted && left == kSlot0);
        assert(panel == staging.data && !direct.confirmed && !nx769j_resident_capture(gop));
        edge(); assert(direct.proof.posted && flush == kPipeMask && panel == staging.data);
        edge(); shown(-1);
        assert(panel.front() == 0x11 && panel.back() == 0x11 && !direct.confirmed);
        return 0;
    }
    flush = 0;
    // The shadow changed without an edge. A stale VSync can arm once.
    direct.timing.queued = 0;
    assert(nx769j_resident_flip_poll() == Action::None && !nx769j_resident_recheck_pending());
    direct.timing.queued = 1;
    pitch++;
    assert(nx769j_resident_flip_poll() == Action::None && !nx769j_resident_recheck_pending());
    pitch--;
    assert(nx769j_resident_flip_poll() == Action::CheckAgain && nx769j_resident_recheck_pending());
    assert(nx769j_resident_flip_poll() == Action::None);
    assert(!direct.confirmed && nx769j_resident_flip_pending());
    ++regs[kMdpFrame / 4]; pitch++;
    nx769j_resident_flip_poll();
    assert(!direct.confirmed);
    pitch--; edge(); shown(0);
    assert(direct.confirmed == 1 && postSamples == 1 && nx769j_mini_pending());
    uint32_t number = 0;
    assert(nx769j_mini_read(nx769j_mini_pending(), &number, 13, [](unsigned y, const uint32_t *p) {
        assert(y == 13 && p == pages[0].data() && *swap.gate);
    }) && number == 2);
    if (mode == Stream) {
        for (unsigned n = 1; n <= 180; n += 2) {
            int active = int((n-1)%3), pending = int(n%3), next = int((n+1)%3);
            post(pending);
            reserve(next); // all three pages are now in use
            const auto old = offers;
            assert(!present() && offers == old && !nx769j_mini_pending());
            assert(direct.front == active && direct.pending == pending && direct.lease == next);
            reply(next);
            const auto replied = ticks;
            ticks += 123000;
            assert(!present() && !swap.pending && swap.input && completedSlot == unsigned(next+1));
            assert(direct.gpuDone == replied);
            assert(direct.front == active && direct.pending == pending && direct.lease == next);
            assert(nx769j_resident_copy_ready() < 0 && !nx769j_resident_capture(gop));
            if (n == 1) {
                regs[kAutoRefresh / 4] = 0;
                edge(); // changed source requires a new baseline
                assert(direct.front == active && direct.pending == pending);
            }
            edge(); shown(pending);
            assert(continuations == (n+1)/2);
            assert(present() && !swap.input && !completedSlot && direct.pending == next && offers == old);
            edge(); shown(next);
            assert(panel == staging.data && direct.confirmed == n+2 && direct.posted == n+2);
        }
        assert(!cpuFrames && !disables && presentCompletions == 3 && !direct.disabled);
        assert(reservations == 181 && releases == 181 && postSamples == 181 && preSamples == 181);
        assert(previewCopies == 182 && !latches);
        assert(continuations == 90);
        return 0;
    }
    if (mode == Reverted) {
        assert(nx769j_resident_copy_ready() < 0 && direct.restoring && direct.front == 0);
        assert(!nx769j_resident_capture(gop) && nx769j_resident_flip_pending());
        assert(left == kSplash && right == kSplash && flush == kPipeMask && panel.front() == 0x11);
        flush = 0; nx769j_resident_flip_poll();
        assert(nx769j_resident_copy_ready() < 0 && !flush); // do not repost
        edge(); shown(-1);
        assert(nx769j_resident_copy_ready() == 1 && !direct.disabled);
        post(1); edge(); shown(1);
        assert(!present(false) && direct.restoring);
        edge(); assert(present(false) && cpuFrames == 1);
        return 0;
    }
    if (mode == Slow || mode == Blackout) {
        post(1);
        if (mode == Blackout) pipeMask = 0;
        ticks += 51000000;
        nx769j_resident_flip_poll();
        assert(direct.disabled && direct.restoring && !direct.proof.posted);
        assert(left == direct.address(1) && direct.front == 0 && direct.pending == 1);
        assert(!present() && !swap.input && reservations == 2 && releases == 2);
        if (mode == Blackout) {
            edge(); assert(!direct.proof.posted && left == direct.address(1));
            pipeMask = 3;
        }
        edge();
        assert(direct.restoring && direct.proof.posted && flush == kPipeMask);
        assert(left == kSplash && right == kSplash && panel.front() == 0x22);
        flush = 0;
        nx769j_resident_flip_poll();
        assert(!flush && !present() && !direct.proof.confirm(direct.reader(), kSplash, nullptr));
        edge(); shown(-1);
        reserve(-1); reply(-1); assert(present() && panel == staging.data);
        assert(direct.confirmed == 1 && direct.posted == 2 && reservations == 2);
        return 0;
    }
    if (mode == PausedFront || mode == PausedPending || mode == RearmRefused || mode == CachedPage) {
        if (mode == PausedPending) post(1);
        pipeMask = 1;
        assert(!present() && !swap.input && direct.paused && direct.front == 0);
        assert(!direct.proof.posted || direct.pending == 1);
        pipeMask = 3;
        edge();
        assert(direct.restoring && direct.proof.posted && flush == kPipeMask);
        edge(); shown(-1);
        if (mode == RearmRefused || mode == CachedPage) {
            stage(); edge();
            if (mode == CachedPage) { badMap = true; maps[0].pa += 4096; }
            else refuse = true;
            stage();
            assert(direct.disabled && !direct.paused);
            badMap = refuse = false; edge(); stage();
            assert(reservations == 1);
        } else {
            resume(mode == PausedPending ? 2 : 1);
        }
        return 0;
    }
    if (mode == ThirdWriting || mode == ThirdTagged || mode == ThirdTimeout) {
        post(1); reserve(2);
        if (mode == ThirdTagged) { reply(2); assert(!present() && direct.gpuDone); }
        pipeMask = 1;
        assert(nx769j_resident_flip_poll() == Action::None);
        assert(direct.paused && direct.front == 0 && direct.pending == 1 && direct.lease == 2);
        assert(!present() && releases == 2 && reservations == 3 && !direct.restoring);
        if (mode == ThirdTimeout) {
            ticks += 50000000;
            nx769j_resident_flip_poll();
            assert(direct.disabled && direct.restoring && direct.lease == 2 && !direct.paused);
        }
        pipeMask = 3; edge();
        assert(!continuations && releases == 2 && direct.lease == 2);
        if (mode != ThirdTimeout) {
            assert(!direct.restoring && direct.front == 1 && direct.pending < 0);
            if (mode == ThirdWriting) { assert(!present() && swap.pending); reply(2); }
            assert(!present() && releases == 3 && direct.lease < 0);
        }
        assert(direct.restoring && flush == kPipeMask && left == kSplash);
        assert(panel.front() == 0x22 && panel.back() == 0x22);
        edge(); shown(-1);
        if (mode == ThirdTimeout) {
            assert(direct.lease == 2 && releases == 2 && swap.pending);
            reply(2);
        }
        assert(present() && !swap.input && cpuFrames == 1 && panel.front() == 0 && releases == 3);
        assert(direct.posted == 2 && !completedSlot && !reservedSlot);
        if (mode == ThirdTimeout) {
            stage(); edge(); stage(); assert(direct.disabled && reservations == 3);
        } else resume(2);
        return 0;
    }
    reserve(1);
    if (mode == LateTag) {
        ticks += 300000000;
        assert(!present() && swap.pending && direct.front == 0 && direct.lease == 1);
        assert(!present() && releases == 1 && !disables && !direct.disabled);
        reply(1); assert(present()); edge(); shown(1);
        assert(releases == 2 && !cpuFrames && direct.confirmed == 2);
        return 0;
    }
    if (mode == ModeChange || mode == LostReservation) panelHz = 60;
    if (mode == LostReservation) reservedSlot = 3;
    if (mode == Inconsistent) {
        pitch++;
        reply(1); assert(!present() && !present() && !present());
        assert(direct.disabled && direct.restoring && !direct.proof.posted && !flush);
        pitch--; edge();
    } else {
        reply(mode == WrongSlot ? 2 : mode == Missing || mode == Failed ? -1 : 1, mode == Failed ? 14 : 0);
        assert(!present());
    }
    assert(swap.input && direct.restoring && direct.front == 0);
    assert(direct.paused == (mode == ModeChange) && direct.disabled != direct.paused);
    assert(!nx769j_resident_capture(gop) && flush == kPipeMask && left == kSplash);
    assert(panel.front() == 0x11 && releases == 2 && !cpuFrames && direct.confirmed == 1);
    edge(); shown(-1);
    if (mode == Failed) {
        ++submitted;
        assert(!present() && !swap.input && !cpuFrames && !cacheOps && !completedSlot);
        retired = submitted;
    }
    assert(present() && !swap.input);
    if (mode == Missing) assert(panel == staging.data && !cpuFrames && presentCompletions == 4);
    else assert(panel.front() == 0 && cpuFrames == 1 && presentCompletions == 3);
    assert(disables == (mode == Failed ? 1u : 0u));
    if (mode == ModeChange) resume(1);
    else if (mode != Failed) {
        panelHz = 60; stage(); panelHz = 120; edge(); stage();
        assert(direct.disabled && reservations == 2);
    }
}
"""

PROBE = r"""
#include "Nx769jDirectLatch.h"
#include "Nx769jPixelProof.h"
#include <cassert>
#include <cstdlib>
#include <cstdio>
using namespace nx769j_direct_latch;
constexpr unsigned frameBytes = 4464u*2480u;
static uint32_t regs[kMdssBytes/4], pixels[frameBytes/4];
struct IOMemoryMap {
    uint32_t *words;
    unsigned bytes, refs;
    uintptr_t getVirtualAddress() { assert(refs); return uintptr_t(words); }
    unsigned getLength() { return bytes; }
    void release() { assert(refs == 1); --refs; }
};
static IOMemoryMap mdssMap{regs, sizeof(regs), 0}, pixelMap{pixels, sizeof(pixels), 0};
static IOMemoryMap *mapDevice(uint64_t addr, uint64_t size) {
    assert(addr == 0x0ae00000 || addr == kSlot0);
    auto *m = addr == kSlot0 ? &pixelMap : &mdssMap;
    assert(!m->refs && size == m->bytes);
    ++m->refs;
    return m;
}
#define OSSafeReleaseNULL(p) do { if (p) { (p)->release(); (p)=nullptr; } } while (0)
enum Mode { Stable, Crossed, BusyOnce, Switch, WrongPage, WrongPitch, Busy,
            BadSource, BadFrame, Unstable, Mask, BusyAtPost, LatePost, LateEdge };
static Mode mode;
static unsigned frames, sources, flushes, writes, waits;
static unsigned nx769j_dpu_pipe_mask() { return mode == Mask ? 1 : kPipeMask; }
static uint32_t readMMIO(volatile uint32_t *base, unsigned offset) {
    assert(base == regs && mdssMap.refs && offset < kMdssBytes && !(offset & 3));
    if (offset == kAutoRefresh) {
        ++sources;
        if (mode == BadSource) return UINT32_MAX;
        if ((mode == Switch && sources > 1) || (mode == Unstable && !(sources & 1))) return 0;
    }
    if (offset == kMdpFrame) {
        ++frames;
        if (mode == Crossed && frames == 2) ++regs[offset/4];
        if (mode == BadFrame) return UINT32_MAX;
    }
    if (offset == kFlush) {
        ++flushes;
        if (mode == Busy || (mode == BusyOnce && flushes == 1) ||
            (mode == BusyAtPost && flushes >= 3)) return kPipeMask;
    }
    return base[offset/4];
}
static void writeMMIO(volatile uint32_t *base, unsigned offset, uint32_t value) {
    assert(base == regs && mdssMap.refs && !(regs[kFlush/4] & kPipeMask));
    const unsigned order[] = {kVig0 + 0x14, kVig1 + 0x14, kFlush};
    assert(writes < 6 && offset == order[writes%3]);
    assert(value == (offset == kFlush ? kPipeMask : (writes < 3 ? kSlot0 : kSplash)));
    ++writes;
    base[offset/4] = value;
}
static void IODelay(unsigned us) {
    assert(us == 100 && ++waits <= 1000);
    if ((mode == LatePost && writes == 3) || (mode == LateEdge && writes == 6)) return;
    regs[kFlush/4] = 0;
    ++regs[kMdpFrame/4];
    ++regs[kIntfFrame/4];
}
@PROBE@
int main(int argc, char **argv) {
    assert(argc == 2);
    mode = Mode(std::atoi(argv[1]));
    regs[kAutoRefresh/4] = 0x80000001u;
    regs[kMdpFrame/4] = 40;
    regs[kIntfFrame/4] = 7;
    regs[(kVig0+0x14)/4] = kSplash;
    regs[(kVig1+0x14)/4] = mode == WrongPage ? 0xe58f0000u : kSplash;
    regs[(kVig0+0x24)/4] = kStride;
    regs[(kVig1+0x24)/4] = mode == WrongPitch ? kStride + 4 : kStride;
    bool safe = probeDirectLatch(0);
    assert(!pixelMap.refs);
    if (mode == LatePost || mode == LateEdge) {
        assert(!safe && mdssMap.refs && !confirmSplashRecovery());
        if (mode == LatePost) {
            assert(writes == 3);
            regs[kFlush/4] = 0;
            ++regs[kMdpFrame/4];
            assert(!confirmSplashRecovery());
        }
        assert(writes == 6);
        regs[kFlush/4] = 0;
        assert(!confirmSplashRecovery());
        ++regs[kMdpFrame/4];
        safe = confirmSplashRecovery();
    }
    assert(safe && !mdssMap.refs && !restoreMapping);
    if (mode >= WrongPage && mode <= BusyAtPost) assert(!writes);
    else assert(writes == 6 && regs[(kVig0+0x14)/4] == kSplash && regs[(kVig1+0x14)/4] == kSplash);
}
"""


class ResidentDisplay(unittest.TestCase):
    def test_ticket_audit_requires_isolated_direct_output(self):
        flag = 'NX769J_DISPLAY_TICKET_AUDIT'
        builder = DISPLAY.parents[1] / 'scripts/build-nx769j-native-display.py'
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, clear=True):
            output = Path(tmp) / 'audit'
            enabled = runpy.run_path(str(builder))['ticket_audit_enabled']
            self.assertFalse(enabled('0'))
            self.assertFalse(enabled('1'))
            os.environ[flag] = '1'
            with self.assertRaisesRegex(ValueError, flag):
                enabled('1')
            os.environ['NX769J_DISPLAY_OUT'] = str(output)
            with self.assertRaisesRegex(ValueError, flag):
                enabled('0')
            self.assertTrue(enabled('1'))
            output.mkdir()
            (output / 'keep').write_text('prior')
            with self.assertRaisesRegex(ValueError, flag):
                enabled('1')
            self.assertEqual((output / 'keep').read_text(), 'prior')
            os.environ[flag] = 'yes'
            with self.assertRaisesRegex(ValueError, flag):
                enabled('1')

    def test_probe_retries_without_reposting(self):
        text = (DISPLAY / "Nx769jResidentPresenter.cpp").read_text()
        probe = text[text.index("static IOMemoryMap *restoreMapping;"):text.index("static void samplePreview")]
        probe = probe.replace('__asm__ volatile("dsb sy" ::: "memory");', '')
        probe = probe.replace('return registers[offset / 4];', 'return readMMIO(registers, offset);')
        probe = probe.replace('registers[offset / 4] = value;', 'writeMMIO(registers, offset, value);')
        compiler = os.getenv("CXX") or shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            self.skipTest("host C++ compiler required")
        with tempfile.TemporaryDirectory() as path:
            source = Path(path) / 'probe.cpp'
            exe = source.with_suffix(".exe")
            source.write_text(PROBE.replace('@PROBE@', probe))
            subprocess.run([compiler, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                            *shlex.split(os.getenv("CXXFLAGS", "")), "-UNDEBUG",
                            "-I", str(DISPLAY), str(source), "-o", str(exe)], check=True)
            for mode in range(14):
                with self.subTest(mode=mode):
                    out = subprocess.check_output([str(exe), str(mode)], text=True, timeout=10)
                    if mode < 4:
                        self.assertIn("confirmed=1 restore=1", out)
                        self.assertIn("pre_waits=0" if mode == 0 else "pre_waits=1", out)
                    elif mode < 12:
                        self.assertIn("skipped posted=0", out)
                        self.assertNotIn("restore=1", out)
                        self.assertIn("mask=1" if mode == 10 else "pre_waits=500", out)
                    else:
                        self.assertIn("restore=0", out)
                        self.assertIn("DIRECT late restore", out)

    def test_pair_epoch_and_late_restore(self):
        compiler = shutil.which("c++") or shutil.which("clang++")
        if not compiler:
            self.skipTest("host C++ compiler required")
        with tempfile.TemporaryDirectory() as temp:
            exe = Path(temp) / 'direct-latch.exe'
            subprocess.run([compiler, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                            str(DISPLAY.parent / "tests/Nx769jDirectLatch.cpp"),
                            '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True, timeout=10)

    def test_producer_and_lease_completion(self):
        self.run_presenter(False)

    def test_direct_resident_lifetime_and_recovery(self):
        self.run_presenter(True)

    def test_single_ticket_never_retires_or_restarts_a_wait(self):
        self.run_presenter(True, audit=True)

    def run_presenter(self, direct, audit=False):
        text = (DISPLAY / "Nx769jResidentPresenter.cpp").read_text()
        state = text[text.index("struct ResidentSwap"):text.index("// Exercise the same scanout")]
        state += text[text.index("static void samplePreview"):text.index('}\nextern "C" bool nx769j_resident_presenter_start')]
        present = text[text.index('extern "C" bool nx769j_resident_flip_pending'):]
        present = present.replace('__asm__ volatile("dsb sy" ::: "memory");', '')
        with tempfile.TemporaryDirectory() as path:
            # Use the pinned NativeMetal V2 thresholds without a staged build tree.
            patch = SCANOUT.read_text(encoding="utf-8")
            header = patch.split("+++ b/objc/NativeAdrenoMetalV2/NxNativeHalfCodes.h\n")[1]
            lines = header.split("\n--- ", 1)[0].splitlines()
            (Path(path) / "NxNativeHalfCodes.h").write_text(
                "".join(line[1:] + "\n" for line in lines if line.startswith("+")), encoding="utf-8")
            source = Path(path) / "present.cpp"
            binary = source.with_suffix(".exe")
            source.write_text(STUBS + (DIRECT if direct else "") + (AUDIT_STUBS if audit else "") +
                              state + present + (AUDIT_CASES if audit else DIRECT_CASES if direct else CASES))
            compiler = os.getenv("CXX") or shutil.which("clang++") or shutil.which("g++")
            subprocess.run([compiler, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                            *shlex.split(os.getenv("CXXFLAGS", "")), "-UNDEBUG",
                            f"-DNX769J_RESIDENT_DIRECT={int(direct)}",
                            *(['-DNX769J_DISPLAY_TICKET_AUDIT=1'] if audit else []),
                            "-I", str(DISPLAY), str(source), "-o", str(binary)], check=True)
            if audit:
                for mode, count in enumerate((16, 0, 1, 1)):
                    with self.subTest(mode=mode):
                        out = subprocess.check_output([str(binary), str(mode)], text=True, timeout=15)
                        self.assertEqual(out.count('NX769J TICKET q='), count)
                        if mode == 0:
                            self.assertIn('exact=1 writer=0 ns=30000 stop=0', out)
                            self.assertIn('exact=1 writer=32 ns=30000 stop=0', out)
                            self.assertIn('exact=0 writer=0 ns=30000 stop=0', out)
                            self.assertEqual(out.count('ns=30000 stop=1'), 1)
                        if mode == 2:
                            self.assertIn('ns=1000000 stop=1', out)
                return
            if direct:
                for mode in range(64):
                    with self.subTest(scenario=mode):
                        out = subprocess.check_output([str(binary), str(mode)], text=True, timeout=15)
                        if mode == 0:
                            self.assertEqual(out.count('NX769J TL l n='), 181)
                            self.assertEqual(out.count('NX769J TL d n='), 181)
                            self.assertIn('NX769J DIRECT confirmed=181 slot=0 ', out)
                            self.assertEqual(out.count('intervals=60 fps_milli='), 3)
                        if mode in (46, 47, 48):
                            self.assertNotIn('DIRECT off=', out)
                            self.assertIn('off=0', out)
                        if mode == 49:
                            self.assertIn('DIRECT off=reply', out)
                        if 50 <= mode < 57:
                            self.assertIn('DIRECT off=ownership', out)
                        if mode == 5:
                            self.assertNotIn('NX769J TL l n=', out)
                            self.assertNotIn('NX769J TL d n=', out)
                return
            # The boot argument and the cached CPU table have one lifetime per boot.
            for mode in (None, "1", "2", "0", "3", "4294967295"):
                with self.subTest(fb_half=mode):
                    subprocess.run([str(binary)] + ([] if mode is None else [mode]), check=True)


if __name__ == "__main__":
    unittest.main()
